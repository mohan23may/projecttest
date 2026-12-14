"""Sign-in (SPEC.md 15.3, 17.4; programme work package F.3).

`AUTH_MODE=mock`: development sign-in with `Bearer dev:<email>`, for local development only.
`AUTH_MODE=oidc`: bearer JWTs issued by Keycloak (which federates the customer's identity provider). The token must be
signed with RS256 by a key in the issuer's JWKS (found through `OIDC_ISSUER/.well-known/openid-configuration` and
cached for `OIDC_JWKS_TTL` seconds), name `OIDC_ISSUER` as `iss` and `OIDC_AUDIENCE` in `aud`, and be within `exp` and
`nbf`. Claims map to the console's user (docs/IDENTITY-AND-ROLES.md):
- `OIDC_EMAIL_CLAIM` (email) identifies the user;
- `OIDC_TENANT_CLAIM` (tenant_id) is the organisation id; a user can never sign in to another tenant;
- `OIDC_GROUPS_CLAIM` (groups) sets group membership for groups with a matching `external_id` (or name), and
  membership of `OIDC_ADMIN_GROUP` makes the user an organisation admin.
A user seen for the first time is created in the tenant (just-in-time provisioning). The token is not stored.

RS256 (RSASSA-PKCS1-v1_5 with SHA-256, RFC 7518 3.3) is verified with the `cryptography` package; keys under 2048 bits
are refused.

The browser console never holds a token: oauth2-proxy (deploy/components/oauth2-proxy) keeps the session in an
HttpOnly `__Host-` cookie and forwards the user's access token in `OIDC_FORWARDED_TOKEN_HEADER`. A state-changing
request authenticated that way must carry `X-Console-Request: 1`, which a cross-site form cannot send (CSRF defence in
depth on top of SameSite=Lax). The first request of a Keycloak session (`sid`) is written to the audit log as
`auth.sign_in`; `POST /v1/auth/sign-out` writes `auth.sign_out`.

Organisation-admin actions that commit money or capacity (contract accept, reservations, invoices) use
`step_up_org_admin`: with AUTH_MODE=oidc the token's `acr` must reach ORG_ADMIN_MIN_LOA (Keycloak step-up
authentication), else 401 with `WWW-Authenticate: Bearer error="insufficient_user_authentication"` and the `acr_values`
to ask for (OAuth 2.0 Step Up Authentication Challenge, RFC 9470 section 3). AUTH_MODE=mock does not check it.

Operator routes (/v1/internal) take, outside mock mode, an access token from the Keycloak operator realm
(`OPERATOR_OIDC_ISSUER`) with the realm role `OPERATOR_ROLE`; the shared `X-Operator-Key` is accepted only with
AUTH_MODE=mock and is compared in constant time. Every state-changing operator request is written to
`operator_audit_log`.
"""
import base64
import hashlib
import hmac
import json
import logging
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi import Depends, Header, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config, models
from .db import SessionLocal, get_db
from .ratelimit import limiter

log = logging.getLogger("console.auth")

# ------------------------------------------------------------------ JWT and JWKS (OIDC)

MIN_RSA_BITS = 2048


class TokenError(Exception):
    pass


def b64url_decode(s: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except (ValueError, TypeError) as e:
        raise TokenError("malformed token") from e


def _b64int(s: str) -> int:
    return int.from_bytes(b64url_decode(s), "big")


def rs256_verify(signing_input: bytes, signature: bytes, n: int, e: int) -> bool:
    """RSASSA-PKCS1-v1_5 verification with SHA-256."""
    if n.bit_length() < MIN_RSA_BITS:
        return False
    try:
        rsa.RSAPublicNumbers(e, n).public_key().verify(signature, signing_input, padding.PKCS1v15(), hashes.SHA256())
        return True
    except (InvalidSignature, ValueError):
        return False


def _http_json(url: str) -> dict:
    r = httpx.get(url, timeout=5.0)
    r.raise_for_status()
    return r.json()


class JWKSCache:
    """The issuer's signing keys, from its discovery document. Cached for `ttl` seconds; an unknown `kid` refetches
    at most once every `min_refresh` seconds (key rotation without letting tokens force a fetch per request)."""

    def __init__(self, issuer: str, fetch=_http_json, ttl: float = 300, min_refresh: float = 30, clock=time.time,
                 discovery_url: str = "") -> None:
        self.issuer, self.fetch, self.ttl, self.min_refresh, self.clock = issuer, fetch, ttl, min_refresh, clock
        # Where to read the discovery document when the issuer URL is not reachable from the API (a container network);
        # the document must still name the issuer as its `issuer`.
        self.discovery_url = discovery_url or f"{issuer}/.well-known/openid-configuration"
        self.keys: dict[str, tuple[int, int]] = {}
        self.fetched_at = float("-inf")
        self.fetches = 0
        self._lock = threading.Lock()

    def _refresh(self) -> None:
        discovery = self.fetch(self.discovery_url)
        if discovery.get("issuer", "").rstrip("/") != self.issuer:
            raise TokenError("discovery document names another issuer")
        jwks = self.fetch(discovery["jwks_uri"])
        keys = {}
        for k in jwks.get("keys", []):
            if k.get("kty") == "RSA" and k.get("use", "sig") == "sig" and k.get("alg", "RS256") == "RS256" and "kid" in k:
                keys[k["kid"]] = (_b64int(k["n"]), _b64int(k["e"]))
        self.keys, self.fetched_at = keys, self.clock()
        self.fetches += 1

    def key(self, kid: str) -> tuple[int, int]:
        with self._lock:
            now = self.clock()
            if now - self.fetched_at > self.ttl or (kid not in self.keys and now - self.fetched_at > self.min_refresh):
                try:
                    self._refresh()
                except (httpx.HTTPError, KeyError, ValueError) as e:
                    raise TokenError("signing keys unavailable") from e
            if kid not in self.keys:
                raise TokenError("unknown signing key")
            return self.keys[kid]


def decode_token(token: str, jwks: JWKSCache, issuer: str, audience: str, leeway: float = 60, now: float | None = None,
                 max_lifetime: float = 0) -> dict:
    """Verify a compact JWS and return its claims. Raises TokenError."""
    parts = token.split(".")
    if len(parts) != 3:
        raise TokenError("malformed token")
    try:
        header = json.loads(b64url_decode(parts[0]))
        claims = json.loads(b64url_decode(parts[1]))
    except (ValueError, UnicodeDecodeError) as e:
        raise TokenError("malformed token") from e
    if not isinstance(header, dict) or not isinstance(claims, dict):
        raise TokenError("malformed token")
    if header.get("alg") != "RS256":                 # never "none" or an HMAC algorithm keyed with the public key
        raise TokenError("unsupported algorithm")
    n, e = jwks.key(str(header.get("kid", "")))
    if not rs256_verify(f"{parts[0]}.{parts[1]}".encode(), b64url_decode(parts[2]), n, e):
        raise TokenError("bad signature")
    now = time.time() if now is None else now
    if claims.get("iss", "").rstrip("/") != issuer:
        raise TokenError("wrong issuer")
    aud = claims.get("aud")
    if audience not in (aud if isinstance(aud, list) else [aud]):
        raise TokenError("wrong audience")
    exp = claims.get("exp")
    if not isinstance(exp, (int, float)) or now > exp + leeway:
        raise TokenError("token expired")
    nbf = claims.get("nbf")
    if isinstance(nbf, (int, float)) and now + leeway < nbf:
        raise TokenError("token not yet valid")
    iat = claims.get("iat")
    if max_lifetime > 0 and (not isinstance(iat, (int, float)) or exp - iat > max_lifetime):
        raise TokenError("token lifetime too long")
    return claims


_jwks: JWKSCache | None = None


def get_jwks() -> JWKSCache:
    global _jwks
    if _jwks is None or _jwks.issuer != config.OIDC_ISSUER:
        _jwks = JWKSCache(config.OIDC_ISSUER, ttl=config.OIDC_JWKS_TTL, discovery_url=config.OIDC_DISCOVERY_URL)
    return _jwks


def _unauthenticated(message: str):
    raise HTTPException(401, detail={"code": "unauthenticated", "message": message})


def user_from_claims(db: Session, claims: dict) -> models.User:
    """Map verified claims to a console user (just-in-time), its tenant, admin flag and synced groups."""
    email = claims.get(config.OIDC_EMAIL_CLAIM)
    tenant = claims.get(config.OIDC_TENANT_CLAIM)
    if not isinstance(email, str) or "@" not in email or not isinstance(tenant, str):
        _unauthenticated("The token has no email or tenant claim")
    if claims.get("email_verified") is False:
        _unauthenticated("The email address is not verified")
    org = db.get(models.Organisation, tenant)
    if org is None:
        _unauthenticated("Unknown tenant")
    raw_groups = claims.get(config.OIDC_GROUPS_CLAIM) or []
    groups = {g.strip("/").split("/")[-1] for g in raw_groups if isinstance(g, str)}   # Keycloak sends group paths
    user = db.scalar(select(models.User).where(models.User.email == email))
    if user is None:
        user = models.User(organisation_id=org.id, email=email)
        db.add(user)
        db.flush()
    elif user.organisation_id != org.id:
        raise HTTPException(403, detail={"code": "tenant_mismatch", "message": "The user belongs to another tenant"})
    user.is_org_admin = config.OIDC_ADMIN_GROUP in groups
    # Groups that come from the identity provider (external_id set) follow the token; console-made groups are kept.
    org_groups = list(db.scalars(select(models.Group).where(models.Group.organisation_id == org.id)))
    member_of = set(db.scalars(select(models.GroupMember.group_id).where(models.GroupMember.user_id == user.id)))
    for g in org_groups:
        in_token = (g.external_id or g.name) in groups
        if in_token and g.id not in member_of:
            db.add(models.GroupMember(group_id=g.id, user_id=user.id))
        elif not in_token and g.external_id and g.id in member_of:
            db.delete(db.get(models.GroupMember, (g.id, user.id)))
    db.commit()
    return user


UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _bearer(request: Request, authorization: str) -> tuple[str, bool]:
    """The access token and whether it came from oauth2-proxy (a cookie session) rather than from the client."""
    if authorization:
        if not authorization.startswith("Bearer ") or authorization.startswith("Bearer dev:"):
            _unauthenticated("Send Authorization: Bearer <token>")
        return authorization[len("Bearer "):].strip(), False
    header = config.OIDC_FORWARDED_TOKEN_HEADER
    forwarded = request.headers.get(header, "").strip() if header else ""
    if not forwarded:
        _unauthenticated("Send Authorization: Bearer <token>")
    return forwarded, True


class _SeenSessions:
    """Session references already written as sign-ins (bounded, per process; the audit log is checked on a miss)."""

    def __init__(self, size=50_000):
        self.size, self.items, self.lock = size, OrderedDict(), threading.Lock()

    def add(self, key: str) -> bool:
        """True when the key was not seen before."""
        with self.lock:
            if key in self.items:
                self.items.move_to_end(key)
                return False
            self.items[key] = True
            if len(self.items) > self.size:
                self.items.popitem(last=False)
            return True

    def clear(self) -> None:
        with self.lock:
            self.items.clear()


_seen_sessions = _SeenSessions()


def session_ref(claims: dict) -> str | None:
    """A reference to the Keycloak session for the audit log: a hash of `sid` (the session id itself is not stored)."""
    sid = claims.get("sid") or claims.get("session_state")
    if not isinstance(sid, str) or not sid:
        return None
    return "session:" + hashlib.sha256(sid.encode()).hexdigest()[:24]


def _record_sign_in(db: Session, user: models.User, claims: dict, via_console: bool) -> None:
    ref = session_ref(claims)
    if ref is None or not _seen_sessions.add(f"{user.organisation_id}:{ref}"):
        return
    exists = db.scalar(select(models.AuditLog.id).where(models.AuditLog.organisation_id == user.organisation_id,
                                                         models.AuditLog.action == "auth.sign_in",
                                                         models.AuditLog.target == ref).limit(1))
    if exists:
        return
    amr = claims.get("amr") if isinstance(claims.get("amr"), list) else None
    db.add(models.AuditLog(organisation_id=user.organisation_id, actor=user.email, action="auth.sign_in", target=ref,
                           detail={"client": claims.get("azp"), "via": "console" if via_console else "api",
                                   "acr": claims.get("acr"), "amr": amr, "idp": claims.get("identity_provider")}))
    db.commit()


def _oidc_user(request: Request, authorization: str, db: Session) -> models.User:
    if not config.OIDC_ISSUER or not config.OIDC_AUDIENCE:
        raise HTTPException(501, detail={"code": "auth_not_configured", "message": "Set OIDC_ISSUER and OIDC_AUDIENCE"})
    token, via_console = _bearer(request, authorization)
    try:
        claims = decode_token(token, get_jwks(), config.OIDC_ISSUER, config.OIDC_AUDIENCE, config.OIDC_LEEWAY,
                              max_lifetime=config.OIDC_MAX_TOKEN_LIFETIME)
    except TokenError as e:
        _unauthenticated(f"Invalid token: {e}")
    if via_console and request.method in UNSAFE_METHODS and request.headers.get("x-console-request") != "1":
        raise HTTPException(403, detail={"code": "csrf", "message": "Console requests must send X-Console-Request: 1"})
    user = user_from_claims(db, claims)
    request.state.token_claims = claims
    _record_sign_in(db, user, claims, via_console)
    return user


# ------------------------------------------------------------------ the dependency

def current_user(request: Request, authorization: str = Header(default=""), db: Session = Depends(get_db)) -> models.User:
    if config.AUTH_MODE == "oidc":
        user = _oidc_user(request, authorization, db)
    elif config.AUTH_MODE != "mock":
        raise HTTPException(501, detail={"code": "auth_not_configured", "message": "AUTH_MODE must be mock or oidc"})
    else:
        prefix = "Bearer dev:"
        if not authorization.startswith(prefix):
            raise HTTPException(401, detail={"code": "unauthenticated", "message": "Send Authorization: Bearer dev:<email>"})
        user = db.scalar(select(models.User).where(models.User.email == authorization[len(prefix):]))
        if user is None:
            raise HTTPException(401, detail={"code": "unauthenticated", "message": "Unknown user"})
    limiter.check(user.id, user.organisation_id)
    return user


# ------------------------------------------------------------------ step-up for organisation-admin actions

def acr_level(acr) -> int | None:
    """The level of authentication an `acr` claim stands for: a number as Keycloak sends it when no name maps to the
    level, or a name from ACR_LOA_MAP. Unknown values have no level."""
    if isinstance(acr, str) and acr.isdigit():
        return int(acr)
    if isinstance(acr, str) and isinstance(config.ACR_LOA_MAP.get(acr), int):
        return config.ACR_LOA_MAP[acr]
    return None


def _acr_for(level: int) -> str:
    names = sorted((v, k) for k, v in config.ACR_LOA_MAP.items() if isinstance(v, int) and v >= level)
    return names[0][1] if names else str(level)


def step_up_org_admin(request: Request, user: models.User = Depends(current_user)) -> models.User:
    """An organisation admin whose sign-in reached the configured level of authentication (OIDC only)."""
    if not user.is_org_admin:
        raise HTTPException(403, detail={"code": "role_not_allowed", "message": "Organisation admin required"})
    if config.AUTH_MODE != "oidc" or config.ORG_ADMIN_MIN_LOA <= 0:
        return user
    claims = getattr(request.state, "token_claims", None) or {}
    level = acr_level(claims.get("acr"))
    if level is None or level < config.ORG_ADMIN_MIN_LOA:
        wanted = _acr_for(config.ORG_ADMIN_MIN_LOA)
        raise HTTPException(
            401, detail={"code": "step_up_required", "acr_values": wanted,
                         "message": "Sign in again with a second factor to do this (step-up authentication)"},
            headers={"WWW-Authenticate": f'Bearer error="insufficient_user_authentication", '
                                         f'error_description="A stronger sign-in is required", acr_values="{wanted}"'})
    return user


# ------------------------------------------------------------------ operators

@dataclass(frozen=True)
class Operator:
    actor: str
    via: str   # "operator-realm" | "dev-key"


_operator_jwks: JWKSCache | None = None


def get_operator_jwks() -> JWKSCache:
    global _operator_jwks
    if _operator_jwks is None or _operator_jwks.issuer != config.OPERATOR_OIDC_ISSUER:
        _operator_jwks = JWKSCache(config.OPERATOR_OIDC_ISSUER, ttl=config.OIDC_JWKS_TTL,
                                   discovery_url=config.OPERATOR_OIDC_DISCOVERY_URL)
    return _operator_jwks


def _operator_only(message: str):
    raise HTTPException(403, detail={"code": "operator_only", "message": message})


def operator_from_token(token: str) -> Operator:
    """An operator-realm access token: right issuer and audience, the OPERATOR_ROLE realm role, and the MFA level
    (`acr`) when OPERATOR_REQUIRED_ACR is set."""
    if not config.OPERATOR_OIDC_ISSUER:
        raise HTTPException(501, detail={"code": "auth_not_configured", "message": "Set OPERATOR_OIDC_ISSUER"})
    try:
        claims = decode_token(token, get_operator_jwks(), config.OPERATOR_OIDC_ISSUER, config.OPERATOR_OIDC_AUDIENCE,
                              config.OIDC_LEEWAY, max_lifetime=config.OIDC_MAX_TOKEN_LIFETIME)
    except TokenError as e:
        _operator_only(f"Operator token refused: {e}")
    realm_access = claims.get("realm_access")
    roles = realm_access.get("roles", []) if isinstance(realm_access, dict) else []
    if not isinstance(roles, list) or config.OPERATOR_ROLE not in roles:
        _operator_only(f"The token does not carry the {config.OPERATOR_ROLE} role")
    if config.OPERATOR_REQUIRED_ACR and str(claims.get("acr", "")) not in config.OPERATOR_REQUIRED_ACR:
        _operator_only("Sign in again with multi-factor authentication")
    actor = claims.get("preferred_username") or claims.get("email") or claims.get("sub")
    if not isinstance(actor, str) or not actor:
        _operator_only("The token names no operator")
    return Operator(actor=f"operator:{actor}", via="operator-realm")


def _audit_operator(request: Request, op: Operator) -> None:
    """One row per state-changing operator request: who, the route and the path. No body, key or token."""
    if request.method not in UNSAFE_METHODS:
        return
    route = getattr(request.scope.get("route"), "path", None) or request.url.path
    org = request.path_params.get("org_id") or request.path_params.get("organisation_id")
    with SessionLocal() as db:
        db.add(models.OperatorAuditLog(organisation_id=org if isinstance(org, str) else None, actor=op.actor,
                                       method=request.method, route=route, path=request.url.path))
        db.commit()


def operator(request: Request, x_operator_key: str = Header(default=""), authorization: str = Header(default=""),
             x_operator_name: str = Header(default="")) -> Operator:
    if config.AUTH_MODE == "mock":
        # Development only: the shared key, compared in constant time. An operator-realm token works here too.
        # X-Operator-Name lets a demo show two people (a proposer and an approver) on one shared key; it is read only
        # here, in mock mode, and is never trusted outside it.
        if x_operator_key:
            if not hmac.compare_digest(x_operator_key.encode(), config.OPERATOR_KEY.encode()):
                _operator_only("Operator key required")
            name = "".join(ch for ch in x_operator_name.strip().lower() if ch.isalnum() or ch in ".-_@")[:60]
            op = Operator(actor=f"dev-operator:{name}" if name else "dev-operator", via="dev-key")
        elif authorization.startswith("Bearer ") and config.OPERATOR_OIDC_ISSUER:
            op = operator_from_token(authorization[len("Bearer "):].strip())
        else:
            _operator_only("Operator key required")
    else:
        if x_operator_key:
            log.warning("operator key sent outside AUTH_MODE=mock (%s); refused", request.url.path)
            _operator_only("The operator key is not accepted here; sign in to the operator realm")
        token = authorization[len("Bearer "):].strip() if authorization.startswith("Bearer ") else ""
        if not token and config.OIDC_FORWARDED_TOKEN_HEADER:
            token = request.headers.get(config.OIDC_FORWARDED_TOKEN_HEADER, "").strip()
        if not token:
            _operator_only("Send an operator-realm access token (Authorization: Bearer <token>)")
        op = operator_from_token(token)
    _audit_operator(request, op)
    return op
