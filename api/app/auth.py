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

RS256 (RSASSA-PKCS1-v1_5 with SHA-256, RFC 7518 3.3) is verified here with the standard library, so the API needs no
cryptography package for it; only public keys are involved.
"""
import base64
import hashlib
import hmac
import json
import threading
import time

import httpx
from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config, models
from .db import get_db

# ------------------------------------------------------------------ JWT and JWKS (OIDC)

# DER prefix of the DigestInfo for SHA-256 (RFC 8017 9.2).
_SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")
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
    k = (n.bit_length() + 7) // 8
    if n.bit_length() < MIN_RSA_BITS or len(signature) != k:
        return False
    s = int.from_bytes(signature, "big")
    if s >= n:
        return False
    em = pow(s, e, n).to_bytes(k, "big")
    t = _SHA256_PREFIX + hashlib.sha256(signing_input).digest()
    expected = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return hmac.compare_digest(em, expected)


def _http_json(url: str) -> dict:
    r = httpx.get(url, timeout=5.0)
    r.raise_for_status()
    return r.json()


class JWKSCache:
    """The issuer's signing keys, from its discovery document. Cached for `ttl` seconds; an unknown `kid` refetches
    at most once every `min_refresh` seconds (key rotation without letting tokens force a fetch per request)."""

    def __init__(self, issuer: str, fetch=_http_json, ttl: float = 300, min_refresh: float = 30, clock=time.time) -> None:
        self.issuer, self.fetch, self.ttl, self.min_refresh, self.clock = issuer, fetch, ttl, min_refresh, clock
        self.keys: dict[str, tuple[int, int]] = {}
        self.fetched_at = float("-inf")
        self.fetches = 0
        self._lock = threading.Lock()

    def _refresh(self) -> None:
        discovery = self.fetch(f"{self.issuer}/.well-known/openid-configuration")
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


def decode_token(token: str, jwks: JWKSCache, issuer: str, audience: str, leeway: float = 60, now: float | None = None) -> dict:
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
    return claims


_jwks: JWKSCache | None = None


def get_jwks() -> JWKSCache:
    global _jwks
    if _jwks is None or _jwks.issuer != config.OIDC_ISSUER:
        _jwks = JWKSCache(config.OIDC_ISSUER, ttl=config.OIDC_JWKS_TTL)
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


def _oidc_user(authorization: str, db: Session) -> models.User:
    if not config.OIDC_ISSUER or not config.OIDC_AUDIENCE:
        raise HTTPException(501, detail={"code": "auth_not_configured", "message": "Set OIDC_ISSUER and OIDC_AUDIENCE"})
    if not authorization.startswith("Bearer ") or authorization.startswith("Bearer dev:"):
        _unauthenticated("Send Authorization: Bearer <token>")
    try:
        claims = decode_token(authorization[len("Bearer "):].strip(), get_jwks(), config.OIDC_ISSUER,
                              config.OIDC_AUDIENCE, config.OIDC_LEEWAY)
    except TokenError as e:
        _unauthenticated(f"Invalid token: {e}")
    return user_from_claims(db, claims)


# ------------------------------------------------------------------ the dependency

def current_user(authorization: str = Header(default=""), db: Session = Depends(get_db)) -> models.User:
    if config.AUTH_MODE == "oidc":
        return _oidc_user(authorization, db)
    if config.AUTH_MODE != "mock":
        raise HTTPException(501, detail={"code": "auth_not_configured", "message": "OIDC sign-in is not built yet"})
    prefix = "Bearer dev:"
    if not authorization.startswith(prefix):
        raise HTTPException(401, detail={"code": "unauthenticated", "message": "Send Authorization: Bearer dev:<email>"})
    user = db.scalar(select(models.User).where(models.User.email == authorization[len(prefix):]))
    if user is None:
        raise HTTPException(401, detail={"code": "unauthenticated", "message": "Unknown user"})
    return user


def operator(x_operator_key: str = Header(default="")) -> None:
    if x_operator_key != config.OPERATOR_KEY:
        raise HTTPException(403, detail={"code": "operator_only", "message": "Operator key required"})
