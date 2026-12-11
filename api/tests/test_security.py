"""Security baseline (docs/SECURITY.md): startup guard, operator access (operator realm, constant-time dev key, audit),
console sessions through oauth2-proxy (forwarded token, CSRF header, sign-in and sign-out audit, /v1/me), security
headers, CORS, per-user and per-organisation rate limits, token lifetime. Tokens are signed with keys generated here.
"""
import time

import pytest
from sqlalchemy import select

from app import auth, config, models, ratelimit, security
from app.db import SessionLocal

from .conftest import ADMIN, DEV, OTHER, as_user
from .test_platform_identity import AUDIENCE, ISSUER, Key, bearer, claims, org_id

OP_ISSUER = "https://keycloak.test/realms/operators"
OP_AUDIENCE = "operator-api"
OP_KEY = {"X-Operator-Key": "dev-operator-key"}
NEW_ORG = {"name": "Sec Co", "gpu_quota_total": 1, "admin_email": "a@sec.test"}


class Issuer:
    def __init__(self, issuer, keys):
        self.issuer, self.keys = issuer, list(keys)

    def __call__(self, url):
        if url == f"{self.issuer}/.well-known/openid-configuration":
            return {"issuer": self.issuer, "jwks_uri": f"{self.issuer}/protocol/openid-connect/certs"}
        if url == f"{self.issuer}/protocol/openid-connect/certs":
            return {"keys": [k.jwk() for k in self.keys]}
        raise AssertionError(url)


@pytest.fixture(scope="module")
def keys():
    return Key("c1"), Key("o1")


@pytest.fixture()
def realms(client, keys, monkeypatch):
    """Customer realm (console) and operator realm, each with its own signing key."""
    monkeypatch.setattr(config, "OIDC_ISSUER", ISSUER)
    monkeypatch.setattr(config, "OIDC_AUDIENCE", AUDIENCE)
    monkeypatch.setattr(config, "OPERATOR_OIDC_ISSUER", OP_ISSUER)
    monkeypatch.setattr(config, "OPERATOR_OIDC_AUDIENCE", OP_AUDIENCE)
    monkeypatch.setattr(auth, "_jwks", auth.JWKSCache(ISSUER, fetch=Issuer(ISSUER, keys[:1])))
    monkeypatch.setattr(auth, "_operator_jwks", auth.JWKSCache(OP_ISSUER, fetch=Issuer(OP_ISSUER, keys[1:])))
    return keys


@pytest.fixture()
def oidc_mode(realms, monkeypatch):
    monkeypatch.setattr(config, "AUTH_MODE", "oidc")
    return realms


def op_claims(roles=("platform-operator",), **extra):
    now = time.time()
    return {"iss": OP_ISSUER, "aud": OP_AUDIENCE, "exp": now + 300, "iat": now, "sub": "u-1",
            "preferred_username": "alice.ops", "realm_access": {"roles": list(roles)}, "acr": "2", **extra}


def operator_rows():
    with SessionLocal() as db:
        return list(db.scalars(select(models.OperatorAuditLog).order_by(models.OperatorAuditLog.at)))


def audit_rows(org, action):
    with SessionLocal() as db:
        return list(db.scalars(select(models.AuditLog).where(models.AuditLog.organisation_id == org,
                                                              models.AuditLog.action == action)))


# ------------------------------------------------------------------ startup guard

@pytest.fixture()
def key_file(tmp_path):
    f = tmp_path / "signing.pem"
    f.write_text("-----BEGIN PRIVATE KEY-----\n")      # the guard checks presence; the signer reads it at first use
    return str(f)


def test_startup_guard_accepts_development_and_a_complete_oidc_setup(key_file):
    security.startup_guard(security.settings(AUTH_MODE="mock", ENVIRONMENT="dev", DB_CREATE_ALL=True,
                                             BAREMETAL_SIGNING_KEY_FILE=""))           # mock: an ephemeral key is fine
    security.startup_guard(security.settings(AUTH_MODE="oidc", ENVIRONMENT="production", OIDC_ISSUER=ISSUER,
                                             OIDC_AUDIENCE=AUDIENCE, OPERATOR_OIDC_ISSUER=OP_ISSUER, OPERATOR_KEY_SET=False,
                                             CORS_ORIGINS=["https://console.platform.example"], DB_CREATE_ALL=False,
                                             BAREMETAL_SIGNING_KEY_FILE=key_file))


@pytest.mark.parametrize("overrides,message", [
    ({"AUTH_MODE": "mock", "ENVIRONMENT": "production"}, "AUTH_MODE=mock (development sign-in) is refused"),
    ({"AUTH_MODE": "mock", "ENVIRONMENT": "staging"}, "AUTH_MODE=mock (development sign-in) is refused"),
    ({"OPERATOR_KEY_SET": True, "OPERATOR_KEY": "dev-operator-key"}, "the default operator key"),
    ({"OPERATOR_KEY_SET": True, "OPERATOR_KEY": "s3cret-but-shared"}, "OPERATOR_KEY is set"),
    ({"OIDC_ISSUER": ""}, "needs OIDC_ISSUER and OIDC_AUDIENCE"),
    ({"OPERATOR_OIDC_ISSUER": ""}, "needs OPERATOR_OIDC_ISSUER"),
    ({"CORS_ORIGINS": ["*"]}, "CORS_ORIGINS='*' is refused"),
    ({"DB_CREATE_ALL": True}, "DB_CREATE_ALL=1 is for development only"),
    ({"AUTH_MODE": "none"}, "is not one of mock, oidc"),
    ({"BAREMETAL_SIGNING_KEY_FILE": ""}, "BAREMETAL_SIGNING_KEY_FILE is required outside AUTH_MODE=mock"),
    ({"BAREMETAL_SIGNING_KEY_FILE": "/nonexistent/signing.pem"}, "does not exist"),
    ({"ORG_ADMIN_MIN_LOA": 0}, "ORG_ADMIN_MIN_LOA must be 1 or more"),
])
def test_startup_guard_refuses(overrides, message, key_file):
    base = dict(AUTH_MODE="oidc", ENVIRONMENT="production", OIDC_ISSUER=ISSUER, OIDC_AUDIENCE=AUDIENCE,
                OPERATOR_OIDC_ISSUER=OP_ISSUER, OPERATOR_KEY_SET=False, CORS_ORIGINS=["https://console.platform.example"],
                DB_CREATE_ALL=False, BAREMETAL_SIGNING_KEY_FILE=key_file)
    with pytest.raises(security.StartupError, match=message.replace("(", r"\(").replace(")", r"\)").replace("*", r"\*")):
        security.startup_guard(security.settings(**{**base, **overrides}))


def test_the_api_process_refuses_to_start_with_mock_sign_in_in_production(tmp_path):
    import subprocess
    import sys
    env = {"PATH": "/usr/bin:/bin", "AUTH_MODE": "mock", "ENVIRONMENT": "production",
           "DATABASE_URL": f"sqlite:///{tmp_path}/x.db"}
    r = subprocess.run([sys.executable, "-c", "import app.main"], env=env, capture_output=True, text=True,
                       cwd=str(__import__("pathlib").Path(__file__).resolve().parent.parent))
    assert r.returncode != 0 and "development sign-in" in r.stderr
    env.update(AUTH_MODE="oidc", OIDC_ISSUER=ISSUER, OIDC_AUDIENCE=AUDIENCE, OPERATOR_OIDC_ISSUER=OP_ISSUER,
               OPERATOR_KEY="dev-operator-key", CORS_ORIGINS="https://console.platform.example")
    r = subprocess.run([sys.executable, "-c", "import app.main"], env=env, capture_output=True, text=True,
                       cwd=str(__import__("pathlib").Path(__file__).resolve().parent.parent))
    assert r.returncode != 0 and "default operator key" in r.stderr


# ------------------------------------------------------------------ operator access

def test_dev_operator_key_is_checked_in_constant_time_and_audited(client, monkeypatch):
    calls = []
    real = auth.hmac.compare_digest
    monkeypatch.setattr(auth.hmac, "compare_digest", lambda a, b: calls.append(1) or real(a, b))
    assert client.post("/v1/internal/organisations", json=NEW_ORG, headers={"X-Operator-Key": "dev-operator-kez"}).status_code == 403
    r = client.post("/v1/internal/organisations", json=NEW_ORG, headers=OP_KEY)
    assert r.status_code == 201 and len(calls) == 2
    rows = operator_rows()
    assert [(x.actor, x.method, x.route) for x in rows] == [("dev-operator", "POST", "/v1/internal/organisations")]
    client.put(f"/v1/internal/organisations/{r.json()['id']}/entitlements", json={"services": ["k8s"]}, headers=OP_KEY)
    assert operator_rows()[-1].organisation_id == r.json()["id"]
    client.get("/v1/internal/runtimes", headers=OP_KEY)
    assert len(operator_rows()) == 2          # reads are not written to the audit log


def test_operator_realm_token_outside_mock(client, oidc_mode):
    _, op_key = oidc_mode
    good = bearer(op_key.sign(op_claims()))
    r = client.post("/v1/internal/organisations", json=NEW_ORG, headers=good)
    assert r.status_code == 201, r.text
    assert operator_rows()[-1].actor == "operator:alice.ops"
    # the shared key is never accepted outside mock mode, not even the right one
    assert client.post("/v1/internal/organisations", json={**NEW_ORG, "name": "K"}, headers=OP_KEY).status_code == 403
    # a token without the operator role, from the customer realm, or with a wrong audience is refused
    for h in (bearer(op_key.sign(op_claims(roles=["offline_access"]))),
              bearer(oidc_mode[0].sign(claims(org_id(client, "Harbour Bank"), groups=["org-admins"]))),
              bearer(op_key.sign(op_claims(aud="console-api"))),
              bearer(op_key.sign({**op_claims(), "iss": ISSUER})),
              {}):
        r = client.post("/v1/internal/organisations", json={**NEW_ORG, "name": "Y"}, headers=h)
        assert r.status_code == 403 and r.json()["error"]["code"] == "operator_only", r.text
    assert len(operator_rows()) == 1


def test_operator_mfa_level_can_be_required(client, oidc_mode, monkeypatch):
    _, op_key = oidc_mode
    monkeypatch.setattr(config, "OPERATOR_REQUIRED_ACR", ["2"])
    assert client.get("/v1/internal/runtimes", headers=bearer(op_key.sign(op_claims(acr="1")))).status_code == 403
    assert client.get("/v1/internal/runtimes", headers=bearer(op_key.sign(op_claims(acr="2")))).status_code == 200


def test_operator_token_is_not_a_customer_sign_in(client, oidc_mode):
    _, op_key = oidc_mode
    assert client.get("/v1/me", headers=bearer(op_key.sign(op_claims()))).status_code == 401


# ------------------------------------------------------------------ console session through oauth2-proxy

def fwd(token, **extra):
    return {"X-Forwarded-Access-Token": token, **extra}


def test_console_session_via_forwarded_token_and_csrf_header(client, oidc_mode):
    harbour = org_id(client, "Harbour Bank")
    token = oidc_mode[0].sign(claims(harbour, email="lead@harbourbank.test", groups=["org-admins"], sid="kc-session-1"))
    me = client.get("/v1/me", headers=fwd(token))
    assert me.status_code == 200, me.text
    assert me.json()["email"] == "lead@harbourbank.test" and me.json()["organisation"]["name"] == "Harbour Bank"
    assert me.json()["auth_mode"] == "oidc" and me.json()["is_org_admin"] is True and me.json()["token_expires_at"]
    # a state-changing request from the cookie session needs the console's header (a cross-site form cannot send it)
    r = client.post("/v1/projects", json={"name": "csrf-p"}, headers=fwd(token))
    assert r.status_code == 403 and r.json()["error"]["code"] == "csrf"
    assert client.post("/v1/projects", json={"name": "csrf-p"}, headers=fwd(token, **{"X-Console-Request": "1"})).status_code == 201
    # a client that sends its own bearer token (CLI, SDK) is not a cookie session: no console header needed
    assert client.post("/v1/projects", json={"name": "cli-p"}, headers=bearer(token)).status_code == 201
    # a forged forwarded token is still a token: it must verify
    assert client.get("/v1/me", headers=fwd(token[:-4] + "AAAA")).status_code == 401
    # dev sign-in is never read from the forwarded header either
    assert client.get("/v1/me", headers=fwd("dev:admin@harbourbank.test")).status_code == 401


def test_sign_in_and_sign_out_are_audited_without_tokens(client, oidc_mode):
    harbour = org_id(client, "Harbour Bank")
    token = oidc_mode[0].sign(claims(harbour, email="u1@harbourbank.test", sid="kc-session-42", azp="console",
                                     acr="1", amr=["pwd", "otp"]))
    for _ in range(3):
        assert client.get("/v1/me", headers=fwd(token)).status_code == 200
    auth._seen_sessions.clear()            # another API replica: the audit log, not memory, prevents a duplicate
    assert client.get("/v1/organisation", headers=fwd(token)).status_code == 200
    rows = audit_rows(harbour, "auth.sign_in")
    assert len(rows) == 1
    row = rows[0]
    assert row.actor == "u1@harbourbank.test" and row.target.startswith("session:") and "kc-session-42" not in row.target
    assert row.detail == {"client": "console", "via": "console", "acr": "1", "amr": ["pwd", "otp"], "idp": None}
    assert token not in str(row.detail)
    second = oidc_mode[0].sign(claims(harbour, email="u1@harbourbank.test", sid="kc-session-43"))
    client.get("/v1/me", headers=fwd(second))
    assert len(audit_rows(harbour, "auth.sign_in")) == 2
    r = client.post("/v1/auth/sign-out", headers=fwd(token, **{"X-Console-Request": "1"}))
    assert r.status_code == 204
    out = audit_rows(harbour, "auth.sign_out")
    assert len(out) == 1 and out[0].target == row.target


def test_me_and_session_audit_are_per_tenant(client, oidc_mode):                          # tenant isolation
    harbour, other = org_id(client, "Harbour Bank"), org_id(client, "Other Co")
    a = oidc_mode[0].sign(claims(harbour, email="ta@harbourbank.test", sid="s-a"))
    b = oidc_mode[0].sign(claims(other, email="tb@other.test", sid="s-b"))
    assert client.get("/v1/me", headers=bearer(a)).json()["organisation"]["id"] == harbour
    assert client.get("/v1/me", headers=bearer(b)).json()["organisation"]["id"] == other
    assert [r.actor for r in audit_rows(harbour, "auth.sign_in")] == ["ta@harbourbank.test"]
    assert [r.actor for r in audit_rows(other, "auth.sign_in")] == ["tb@other.test"]
    client.post("/v1/auth/sign-out", headers=bearer(b))
    assert audit_rows(harbour, "auth.sign_out") == []


def test_me_and_sign_out_in_mock_mode(client):
    me = client.get("/v1/me", headers=ADMIN).json()
    assert me["email"] == "admin@harbourbank.test" and me["auth_mode"] == "mock" and me["token_expires_at"] is None
    assert client.get("/v1/me", headers=OTHER).json()["organisation"]["id"] != me["organisation"]["id"]
    assert client.get("/v1/me").status_code == 401
    assert client.post("/v1/auth/sign-out", headers=DEV).status_code == 204
    assert audit_rows(me["organisation"]["id"], "auth.sign_out")[0].actor == "dev@harbourbank.test"


def test_long_lived_tokens_are_refused(client, oidc_mode):
    harbour = org_id(client, "Harbour Bank")
    now = time.time()
    long = oidc_mode[0].sign(claims(harbour, iat=now, exp=now + 7 * 24 * 3600))
    r = client.get("/v1/me", headers=bearer(long))
    assert r.status_code == 401 and "lifetime" in r.json()["error"]["message"]
    no_iat = claims(harbour)
    del no_iat["iat"]
    assert client.get("/v1/me", headers=bearer(oidc_mode[0].sign(no_iat))).status_code == 401


# ------------------------------------------------------------------ headers and CORS

def test_security_headers_on_api_responses(client):
    for path, headers in (("/healthz", {}), ("/v1/organisation", ADMIN), ("/v1/organisation", {}), ("/v1/nope", ADMIN)):
        h = client.get(path, headers=headers).headers
        assert h["strict-transport-security"].startswith("max-age=63072000")
        assert h["x-content-type-options"] == "nosniff"
        assert h["referrer-policy"] == "no-referrer"
        assert h["x-frame-options"] == "DENY"
        assert "frame-ancestors 'none'" in h["content-security-policy"] and "default-src 'none'" in h["content-security-policy"]
        assert "camera=()" in h["permissions-policy"]
    assert client.get("/v1/organisation", headers=ADMIN).headers["cache-control"] == "no-store"
    docs = client.get("/docs").headers["content-security-policy"]
    assert "cdn.jsdelivr.net" in docs and "frame-ancestors 'none'" in docs


def test_cors_allows_only_the_console_origin(client):
    pre = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"}
    ok = client.options("/v1/projects", headers={"Origin": "http://localhost:3000", **pre})
    assert ok.status_code == 200 and ok.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "access-control-allow-credentials" not in ok.headers
    bad = client.options("/v1/projects", headers={"Origin": "https://evil.example", **pre})
    assert bad.status_code == 400 and "access-control-allow-origin" not in bad.headers
    r = client.get("/v1/organisation", headers={"Origin": "https://evil.example", **ADMIN})
    assert "access-control-allow-origin" not in r.headers
    odd = client.options("/v1/projects", headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "TRACE"})
    assert odd.status_code == 400


# ------------------------------------------------------------------ rate limits

def test_per_user_rate_limit(client, monkeypatch):
    monkeypatch.setattr(config, "RATE_LIMIT_USER_PER_MINUTE", 60)
    monkeypatch.setattr(config, "RATE_LIMIT_USER_BURST", 5)
    ratelimit.limiter.reset()
    codes = [client.get("/v1/organisation", headers=ADMIN).status_code for _ in range(7)]
    assert codes == [200] * 5 + [429] * 2
    r = client.get("/v1/organisation", headers=ADMIN)
    assert r.json()["error"]["code"] == "rate_limited" and int(r.headers["retry-after"]) >= 1
    assert client.get("/v1/organisation", headers=OTHER).status_code == 200     # another user is not affected


def test_per_organisation_rate_limit_and_refill(client, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr(ratelimit.limiter, "clock", lambda: t[0])
    monkeypatch.setattr(config, "RATE_LIMIT_ORG_PER_MINUTE", 60)
    monkeypatch.setattr(config, "RATE_LIMIT_ORG_BURST", 4)
    ratelimit.limiter.reset()
    codes = [client.get("/v1/organisation", headers=h).status_code for h in (ADMIN, DEV, ADMIN, DEV, as_user("app@harbourbank.test"))]
    assert codes == [200, 200, 200, 200, 429]                         # Harbour Bank's bucket, shared by its users
    assert client.get("/v1/organisation", headers=OTHER).status_code == 200
    t[0] += 1.0                                                       # one token per second refills
    assert client.get("/v1/organisation", headers=DEV).status_code == 200
    assert client.get("/v1/organisation", headers=DEV).status_code == 429


def test_rate_limit_buckets_hold_only_ids(client):
    client.get("/v1/organisation", headers=ADMIN)
    assert all(k.startswith(("u:", "o:")) and "@" not in k for k in ratelimit.limiter.buckets)


def test_discovery_can_be_read_from_an_internal_url(keys):
    """docker compose: the browser's issuer (localhost) is not reachable from the API; the document still names it."""
    seen = []
    internal = "http://keycloak:8080/realms/platform/.well-known/openid-configuration"

    def fetch(url):
        seen.append(url)
        if url == internal:
            return {"issuer": ISSUER, "jwks_uri": "http://keycloak:8080/certs"}
        if url == "http://keycloak:8080/certs":
            return {"keys": [keys[0].jwk()]}
        raise AssertionError(url)
    token = keys[0].sign(claims("t-1"))
    cache = auth.JWKSCache(ISSUER, fetch=fetch, discovery_url=internal)
    assert auth.decode_token(token, cache, ISSUER, AUDIENCE)["tenant_id"] == "t-1"
    assert seen == [internal, "http://keycloak:8080/certs"]
    lying = auth.JWKSCache(ISSUER, fetch=lambda url: {"issuer": "http://evil.test", "jwks_uri": "x"}, discovery_url="http://x/d")
    with pytest.raises(auth.TokenError):
        auth.decode_token(token, lying, ISSUER, AUDIENCE)


def test_signing_key_provisioning_script_never_replaces_a_key(tmp_path):
    import os
    import subprocess
    import sys
    path = tmp_path / "signing.pem"
    run = lambda: subprocess.run([sys.executable, "scripts/make_signing_key.py", str(path)], capture_output=True, text=True,
                                 cwd=str(__import__("pathlib").Path(__file__).resolve().parent.parent), check=True).stdout
    first, second = run(), run()
    assert first.startswith("signing key created: ed25519:") and second.startswith("signing key kept: ")
    assert first.split(": ")[1] == second.split(": ")[1]
    assert oct(os.stat(path).st_mode & 0o777) == "0o600" and "PRIVATE KEY" not in first + second


# ------------------------------------------------------------------ step-up (acr) for org-admin money and contract actions

STEP_UP_ROUTES = [
    ("post", "/v1/platform/reservations", {"gpu_type": "H200", "gpus": 8, "months": 6}),
    ("get", "/v1/platform/billing/invoices", None),
]


def admin_token(oidc_mode, org, **extra):
    return oidc_mode[0].sign(claims(org, email="cfo@harbourbank.test", groups=["org-admins"], **extra))


@pytest.mark.parametrize("acr", [None, "0", "1", "silver"])
def test_step_up_refuses_org_admin_without_enough_acr_in_oidc_mode(client, oidc_mode, acr):
    harbour = org_id(client, "Harbour Bank")
    extra = {} if acr is None else {"acr": acr}
    h = bearer(admin_token(oidc_mode, harbour, **extra))
    assert client.get("/v1/me", headers=h).status_code == 200          # ordinary use is unaffected
    for method, path, body in STEP_UP_ROUTES + [("post", "/v1/platform/contract/accept", {})]:
        r = getattr(client, method)(path, headers=h, **({"json": body} if body is not None else {}))
        assert r.status_code == 401, (path, r.text)
        assert r.json()["error"]["code"] == "step_up_required" and r.json()["error"]["acr_values"] == "gold"
        assert 'error="insufficient_user_authentication"' in r.headers["www-authenticate"]
        assert 'acr_values="gold"' in r.headers["www-authenticate"]


@pytest.mark.parametrize("acr", ["gold", "2", "3"])
def test_step_up_accepts_org_admin_with_enough_acr(client, oidc_mode, acr):
    harbour = org_id(client, "Harbour Bank")
    h = bearer(admin_token(oidc_mode, harbour, acr=acr))
    assert client.get("/v1/platform/billing/invoices", headers=h).status_code != 401
    assert client.post("/v1/platform/reservations", json=STEP_UP_ROUTES[0][2], headers=h).status_code not in (401, 403)


def test_step_up_never_promotes_a_non_admin(client, oidc_mode):
    harbour = org_id(client, "Harbour Bank")
    h = bearer(oidc_mode[0].sign(claims(harbour, acr="gold")))       # ML engineering, not an org admin
    r = client.get("/v1/platform/billing/invoices", headers=h)
    assert r.status_code == 403


def test_step_up_level_is_configurable(client, oidc_mode, monkeypatch):
    monkeypatch.setattr(config, "ORG_ADMIN_MIN_LOA", 1)
    harbour = org_id(client, "Harbour Bank")
    assert client.get("/v1/platform/billing/invoices", headers=bearer(admin_token(oidc_mode, harbour, acr="silver"))).status_code == 200
    assert auth.acr_level("gold") == 2 and auth.acr_level("1") == 1 and auth.acr_level(None) is None and auth.acr_level("x") is None


def test_mock_mode_needs_no_step_up(client):
    assert client.get("/v1/platform/billing/invoices", headers=ADMIN).status_code == 200
    assert client.post("/v1/platform/reservations", json=STEP_UP_ROUTES[0][2], headers=ADMIN).status_code == 201
