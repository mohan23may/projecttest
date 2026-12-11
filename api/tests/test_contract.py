"""The tenant contract (products/platform/contract.py): committed, reserved and allocated capacity, and the
organisation admin's signed sign-off of the order's terms."""
from sqlalchemy import select

from app import models as core
from app.db import SessionLocal
from app.products.platform import models as pm

from .conftest import ADMIN, DEV, OTHER, as_user
from .platform_util import OPERATOR

MONEY = ("amount", "price", "cost", "usd", "rate", "invoice")


def keys(v, path=""):
    if isinstance(v, dict):
        for k, x in v.items():
            yield k
            yield from keys(x)
    elif isinstance(v, list):
        for x in v:
            yield from keys(x)


def org_id(client, headers):
    return client.get("/v1/organisation", headers=headers).json()["id"]


def test_contract_shows_the_order_and_capacity_unsigned(client, project):
    oid = org_id(client, ADMIN)
    client.put(f"/v1/internal/platform/organisations/{oid}/quotas", json={"quotas": {"H200": 24, "H100": 8}}, headers=OPERATOR)
    c = client.get("/v1/platform/contract", headers=ADMIN)
    assert c.status_code == 200, c.text
    c = c.json()
    assert c["order"]["order_ref"] == "ORD-2026-0117" and c["order"]["billing_mode"] == "usage"
    assert c["order"]["tenancy"] == "shared" and c["order"]["sovereign"] is False and "k8s" in c["order"]["services"]
    assert c["committed"] == {"gpus": 32, "by_gpu_type": {"H100": 8, "H200": 24}}
    assert c["allocated_to_projects"]["gpus"] == 8
    assert [(p["name"], p["gpu_quota"]) for p in c["allocated_to_projects"]["projects"]] == [("demo-prod", 8)]
    assert c["unallocated"] == 24 == client.get("/v1/organisation", headers=ADMIN).json()["gpu_quota_free"]
    assert c["reserved"] == {"gpus": 0, "pools": []} and c["sign_off"] is None


def test_contract_is_for_org_admins_and_one_tenant(client):
    assert client.get("/v1/platform/contract", headers=DEV).status_code == 403
    assert client.post("/v1/platform/contract/accept", headers=DEV).status_code == 403
    assert client.post("/v1/platform/contract/verify", headers=DEV).status_code == 403
    theirs = client.get("/v1/platform/contract", headers=OTHER).json()          # Other Co has no tenant order
    assert theirs["order"] is None and theirs["sign_off"] is None and theirs["committed"]["gpus"] == 8
    assert client.post("/v1/platform/contract/accept", headers=OTHER).status_code == 404
    client.post("/v1/platform/contract/accept", headers=ADMIN)
    assert client.get("/v1/platform/contract", headers=OTHER).json()["sign_off"] is None
    assert client.post("/v1/platform/contract/verify", headers=OTHER).status_code == 404


def test_accept_is_signed_idempotent_and_audited(client):
    first = client.post("/v1/platform/contract/accept", headers=ADMIN)
    assert first.status_code == 200, first.text
    s = first.json()
    assert s["signed_by"] == "admin@harbourbank.test" and len(s["terms_sha256"]) == 64 and s["key_id"].startswith("ed25519:")
    again = client.post("/v1/platform/contract/accept", headers=ADMIN).json()
    assert again == s
    assert client.get("/v1/platform/contract", headers=ADMIN).json()["sign_off"] == s
    v = client.post("/v1/platform/contract/verify", headers=ADMIN).json()
    assert v["valid"] is True and v["signature_valid"] and v["terms_match"]
    with SessionLocal() as db:
        rows = db.scalars(select(core.AuditLog).where(core.AuditLog.action == "contract.accept")).all()
        assert len(rows) == 1 and rows[0].target == s["id"] and rows[0].actor == "admin@harbourbank.test"
        assert set(rows[0].detail) == {"order_id"}                               # ids only
        assert db.scalar(select(pm.ContractSignOff)).payload.count(s["terms_sha256"]) == 1


def test_verify_detects_changed_terms_and_accept_refuses(client):
    assert client.post("/v1/platform/contract/verify", headers=ADMIN).json() == {"valid": False, "reason": "not_signed",
                                                                                 "signature_valid": False, "terms_match": False}
    client.post("/v1/platform/contract/accept", headers=ADMIN)
    oid = org_id(client, ADMIN)
    client.put(f"/v1/internal/platform/organisations/{oid}/quotas", json={"quotas": {"H200": 40}}, headers=OPERATOR)
    v = client.post("/v1/platform/contract/verify", headers=ADMIN).json()
    assert v["valid"] is False and v["reason"] == "terms_changed" and v["signature_valid"] is True
    r = client.post("/v1/platform/contract/accept", headers=ADMIN)
    assert r.status_code == 409 and r.json()["error"]["code"] == "terms_changed"


def test_verify_detects_a_tampered_signature(client):
    client.post("/v1/platform/contract/accept", headers=ADMIN)
    with SessionLocal() as db:
        s = db.scalar(select(pm.ContractSignOff))
        s.terms_sha256 = "0" * 64                                                # stored hash edited after signing
        db.commit()
    v = client.post("/v1/platform/contract/verify", headers=ADMIN).json()
    assert v["valid"] is False and v["signature_valid"] is False and v["reason"] == "signature_invalid"


def test_contract_carries_no_amounts_under_contract_billing(client):
    o = client.post("/v1/internal/platform/orders", json={"order_ref": "ord-c1", "customer_name": "Northwind Labs",
                                                          "admin_email": "admin@northwind.test", "billing_mode": "contract",
                                                          "gpu_quota_total": 16, "skus": ["k8s-h200-node"]}, headers=OPERATOR)
    assert o.status_code in (200, 201), o.text
    nw = as_user("admin@northwind.test")
    c = client.get("/v1/platform/contract", headers=nw).json()
    assert c["order"]["order_ref"] == "ord-c1" and c["order"]["billing_mode"] == "contract" and c["committed"]["gpus"] == 16
    assert not [k for k in keys(c) if any(m in k.lower() for m in MONEY)]
    assert client.post("/v1/platform/contract/accept", headers=nw).json()["signed_by"] == "admin@northwind.test"
    assert not [k for k in keys(client.get("/v1/platform/contract", headers=ADMIN).json()) if any(m in k.lower() for m in MONEY)]


# ---------------------------------------------------------------- signing key: persistent, rotated, with history

def _rotate(tmp_path, monkeypatch):
    """Retire the current key: its public half goes to the previous-keys file, a new private key becomes current."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from app import config
    from app.products.baremetal import signing
    old_pem = signing.public_pem()
    (tmp_path / "previous.pem").write_text(old_pem)
    new = Ed25519PrivateKey.generate()
    (tmp_path / "current.pem").write_bytes(new.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                             serialization.NoEncryption()))
    monkeypatch.setattr(config, "BAREMETAL_SIGNING_KEY_FILE", str(tmp_path / "current.pem"))
    monkeypatch.setattr(config, "BAREMETAL_SIGNING_PREVIOUS_KEYS_FILE", str(tmp_path / "previous.pem"))
    monkeypatch.setattr(signing, "_key", None)


def test_signatures_survive_a_key_rotation_and_verify_returns_the_key_history(client, tmp_path, monkeypatch):
    from app.products.baremetal import signing
    s = client.post("/v1/platform/contract/accept", headers=ADMIN).json()
    old_kid = s["key_id"]
    _rotate(tmp_path, monkeypatch)
    assert signing.key_id() != old_kid
    v = client.post("/v1/platform/contract/verify", headers=ADMIN).json()
    assert v["valid"] is True and v["key_id"] == old_kid and v["key_status"] == "retired"
    assert v["key_history"] == [{"key_id": signing.key_id(), "status": "current"}, {"key_id": old_kid, "status": "retired"}]
    key = client.get("/v1/bare-metal/signing-key", headers=ADMIN).json()
    assert key["key_id"] == signing.key_id() and key["key_history"] == v["key_history"]


def test_a_signature_from_an_unlisted_key_is_reported_as_unknown(client, tmp_path, monkeypatch):
    from app import config
    from app.products.baremetal import signing
    client.post("/v1/platform/contract/accept", headers=ADMIN)
    _rotate(tmp_path, monkeypatch)
    monkeypatch.setattr(config, "BAREMETAL_SIGNING_PREVIOUS_KEYS_FILE", "")         # the old key was not published
    v = client.post("/v1/platform/contract/verify", headers=ADMIN).json()
    assert v["valid"] is False and v["reason"] == "unknown_key" and v["key_status"] == "unknown"
    assert v["key_history"] == [{"key_id": signing.key_id(), "status": "current"}]


def test_no_ephemeral_signing_key_outside_mock_mode(monkeypatch):
    import pytest
    from app import config
    from app.products.baremetal import signing
    monkeypatch.setattr(config, "AUTH_MODE", "oidc")
    monkeypatch.setattr(config, "BAREMETAL_SIGNING_KEY_FILE", "")
    monkeypatch.setattr(signing, "_key", None)
    with pytest.raises(signing.SigningKeyMissing):
        signing.sign({"x": 1})
