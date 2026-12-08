"""F.3 identity: AUTH_MODE=oidc with Keycloak-style RS256 tokens, checked against a stub JWKS (no network).
The RSA key is generated locally for the test. Covers E3 for sign-in: a user of tenant A cannot reach tenant B.
"""
import base64
import hashlib
import json
import random
import time

import pytest

from app import auth, config

from .conftest import ADMIN

ISSUER = "https://keycloak.test/realms/console"
AUDIENCE = "console-api"


# ---------------------------------------------------------------- a test RSA key, generated here

def _is_probable_prime(n: int, rng: random.Random) -> bool:
    small = (3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47)
    if any(n % p == 0 for p in small):
        return n in small
    d, s = n - 1, 0
    while d % 2 == 0:
        d, s = d // 2, s + 1
    for _ in range(24):
        x = pow(rng.randrange(2, n - 2), d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = pow(x, 2, n)
            if x == n - 1:
                break
        else:
            return False
    return True


def _prime(bits: int, rng: random.Random) -> int:
    while True:
        c = rng.getrandbits(bits) | (1 << bits - 1) | (1 << bits - 2) | 1
        if _is_probable_prime(c, rng):
            return c


def generate_rsa(bits=2048, seed=7):
    rng = random.Random(seed)            # deterministic test key; never used outside tests
    e = 65537
    while True:
        p, q = _prime(bits // 2, rng), _prime(bits // 2, rng)
        phi = (p - 1) * (q - 1)
        if p != q and phi % e and (p * q).bit_length() == bits:
            return p * q, e, pow(e, -1, phi)


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def int_b64(i: int) -> str:
    return b64(i.to_bytes((i.bit_length() + 7) // 8, "big"))


class Key:
    def __init__(self, kid, seed):
        self.kid = kid
        self.n, self.e, self.d = generate_rsa(seed=seed)

    def jwk(self):
        return {"kty": "RSA", "kid": self.kid, "use": "sig", "alg": "RS256", "n": int_b64(self.n), "e": int_b64(self.e)}

    def sign(self, claims, header=None):
        h = {"alg": "RS256", "typ": "JWT", "kid": self.kid, **(header or {})}
        signing_input = f"{b64(json.dumps(h).encode())}.{b64(json.dumps(claims).encode())}"
        k = (self.n.bit_length() + 7) // 8
        t = auth._SHA256_PREFIX + hashlib.sha256(signing_input.encode()).digest()
        em = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
        sig = pow(int.from_bytes(em, "big"), self.d, self.n).to_bytes(k, "big")
        return f"{signing_input}.{b64(sig)}"


@pytest.fixture(scope="module")
def keys():
    return Key("k1", 7), Key("k2", 11)


class StubIssuer:
    """Answers the discovery and JWKS URLs the way Keycloak does."""

    def __init__(self, keys):
        self.keys = list(keys)
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        if url == f"{ISSUER}/.well-known/openid-configuration":
            return {"issuer": ISSUER, "jwks_uri": f"{ISSUER}/protocol/openid-connect/certs"}
        if url == f"{ISSUER}/protocol/openid-connect/certs":
            return {"keys": [k.jwk() for k in self.keys]}
        raise AssertionError(url)


@pytest.fixture()
def oidc(client, keys, monkeypatch):
    stub = StubIssuer(keys[:1])
    monkeypatch.setattr(config, "AUTH_MODE", "oidc")
    monkeypatch.setattr(config, "OIDC_ISSUER", ISSUER)
    monkeypatch.setattr(config, "OIDC_AUDIENCE", AUDIENCE)
    monkeypatch.setattr(auth, "_jwks", auth.JWKSCache(ISSUER, fetch=stub, ttl=300))
    return stub


def org_id(client, name):
    from app.db import SessionLocal
    from app import models
    from sqlalchemy import select
    with SessionLocal() as db:
        return db.scalar(select(models.Organisation.id).where(models.Organisation.name == name))


def claims(tenant, email="new.user@acme.test", groups=("/ML engineering",), **extra):
    now = time.time()
    return {"iss": ISSUER, "aud": [AUDIENCE, "account"], "exp": now + 300, "iat": now, "email": email,
            "email_verified": True, "tenant_id": tenant, "groups": list(groups), **extra}


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def test_valid_token_signs_in_and_maps_claims(client, oidc, keys):
    acme = org_id(client, "Acme Health")
    token = keys[0].sign(claims(acme))
    me = client.get("/v1/organisation", headers=bearer(token))
    assert me.status_code == 200, me.text
    assert me.json()["name"] == "Acme Health" and me.json()["is_org_admin"] is False
    # the ML engineering group came from the token: the user now sees projects bound to it
    admin_token = keys[0].sign(claims(acme, email="lead@acme.test", groups=["org-admins"]))
    assert client.get("/v1/organisation", headers=bearer(admin_token)).json()["is_org_admin"] is True


def test_group_claims_give_project_access(client, oidc, keys):
    acme = org_id(client, "Acme Health")
    groups = {g["name"]: g["id"] for g in client.get("/v1/groups", headers=bearer(keys[0].sign(claims(acme, "a@acme.test", ["org-admins"])))).json()}
    admin = bearer(keys[0].sign(claims(acme, "a@acme.test", ["org-admins"])))
    p = client.post("/v1/projects", json={"name": "oidc-proj", "services": ["k8s"],
                                          "grants": [{"principal_type": "group", "principal_id": groups["ML engineering"], "role": "viewer"}]},
                    headers=admin).json()
    in_group = bearer(keys[0].sign(claims(acme, "x@acme.test", ["/ML engineering"])))
    not_in_group = bearer(keys[0].sign(claims(acme, "y@acme.test", [])))
    assert [x["name"] for x in client.get("/v1/projects", headers=in_group).json()] == ["oidc-proj"]
    assert client.get("/v1/projects", headers=not_in_group).json() == []
    assert client.get(f"/v1/projects/{p['id']}", headers=not_in_group).status_code == 404


@pytest.mark.parametrize("change,reason", [
    ({"iss": "https://evil.test/realms/console"}, "wrong issuer"),
    ({"aud": "another-client"}, "wrong audience"),
    ({"exp": time.time() - 3600}, "token expired"),
    ({"nbf": time.time() + 3600}, "not yet valid"),
])
def test_bad_claims_are_refused(client, oidc, keys, change, reason):
    acme = org_id(client, "Acme Health")
    r = client.get("/v1/organisation", headers=bearer(keys[0].sign(claims(acme, **change))))
    assert r.status_code == 401 and reason in r.json()["error"]["message"]


def test_forged_and_unsigned_tokens_are_refused(client, oidc, keys):
    acme = org_id(client, "Acme Health")
    good = keys[0].sign(claims(acme))
    head, body, sig = good.split(".")
    other_body = b64(json.dumps(claims(acme, email="admin@acme.test", groups=["org-admins"])).encode())
    for token in (f"{head}.{other_body}.{sig}",                                       # changed claims
                  keys[1].sign(claims(acme), header={"kid": "k1"}),                     # signed by another key
                  f"{b64(json.dumps({'alg': 'none', 'kid': 'k1'}).encode())}.{body}.",  # alg none
                  f"{b64(json.dumps({'alg': 'HS256', 'kid': 'k1'}).encode())}.{body}.{sig}",
                  "not-a-jwt", ""):
        assert client.get("/v1/organisation", headers=bearer(token)).status_code == 401
    assert client.get("/v1/organisation", headers=ADMIN).status_code == 401   # dev sign-in is off outside mock mode


def test_tenant_a_user_cannot_reach_tenant_b(client, oidc, keys):                                # E3
    acme, other = org_id(client, "Acme Health"), org_id(client, "Other Co")
    # a token for an existing user of Acme claiming Other Co's tenant is refused
    r = client.get("/v1/organisation", headers=bearer(keys[0].sign(claims(other, email="dev@acme.test"))))
    assert r.status_code == 403 and r.json()["error"]["code"] == "tenant_mismatch"
    r = client.get("/v1/organisation", headers=bearer(keys[0].sign(claims("no-such-tenant"))))
    assert r.status_code == 401
    b = bearer(keys[0].sign(claims(other, email="ops@other.test", groups=["org-admins"])))
    assert client.get("/v1/organisation", headers=b).json()["name"] == "Other Co"
    a_project = client.post("/v1/projects", json={"name": "only-a"}, headers=bearer(keys[0].sign(
        claims(acme, email="boss@acme.test", groups=["org-admins"])))).json()
    assert client.get(f"/v1/projects/{a_project['id']}", headers=b).status_code == 404


def test_jwks_is_cached_and_rotated(client, oidc, keys):
    acme = org_id(client, "Acme Health")
    for _ in range(3):
        assert client.get("/v1/organisation", headers=bearer(keys[0].sign(claims(acme)))).status_code == 200
    assert auth._jwks.fetches == 1                       # one discovery and JWKS fetch for three requests
    oidc.keys.append(keys[1])                            # the issuer rotates in a new key
    auth._jwks.fetched_at -= 31                          # past the minimum refresh interval
    assert client.get("/v1/organisation", headers=bearer(keys[1].sign(claims(acme)))).status_code == 200
    assert auth._jwks.fetches == 2
    unknown = Key.__new__(Key)
    unknown.kid, unknown.n, unknown.e, unknown.d = "k9", keys[1].n, keys[1].e, keys[1].d
    assert client.get("/v1/organisation", headers=bearer(unknown.sign(claims(acme)))).status_code == 401
    assert auth._jwks.fetches == 2                       # an unknown kid does not force a refetch within 30 s


def test_oidc_needs_configuration(client, monkeypatch):
    monkeypatch.setattr(config, "AUTH_MODE", "oidc")
    monkeypatch.setattr(config, "OIDC_ISSUER", "")
    r = client.get("/v1/organisation", headers=ADMIN)
    assert r.status_code == 501 and r.json()["error"]["code"] == "auth_not_configured"


def test_mock_mode_is_unchanged(client):
    assert client.get("/v1/organisation", headers=ADMIN).status_code == 200
    assert client.get("/v1/organisation", headers={"Authorization": "Bearer eyJ.x.y"}).status_code == 401
