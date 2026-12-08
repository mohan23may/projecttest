"""F.4 product and SKU catalogue in Git: loaded and validated at start-up, served with its version and checksum,
refused when invalid or changed without updating the lock, and published to the SKU Studio mock."""
import hashlib

import pytest

from app import config
from app.products.platform import catalogue as cg

from .conftest import ADMIN, OTHER
from .platform_util import OPERATOR

RAW = cg.DEFAULT_PATH.read_bytes()


def test_repository_catalogue_matches_its_lock():
    """Change control: the committed catalogue and lock agree, so an unreviewed edit fails here and at start-up."""
    lock = cg.lock_path(cg.DEFAULT_PATH).read_text().split()
    cat = cg.load()
    assert lock[0] == hashlib.sha256(RAW).hexdigest() == cat.checksum
    assert lock[-1] == cat.version == cat.changelog[0].version


def test_catalogue_served_with_version_and_checksum(client):
    r = client.get("/v1/platform/catalogue", headers=ADMIN)
    assert r.status_code == 200
    body = r.json()
    cat = cg.load()
    assert body["version"] == cat.version and body["checksum"] == cat.checksum
    skus = {s["id"]: s for s in body["skus"]}
    assert skus["vm-h100-half"]["gpu_fraction"] == 0.5 and skus["vm-h100-half"]["gpus_held"] == 0.5
    assert skus["inst-h100-1x-preemptible"]["pricing"] == "preemptible"
    assert {s["id"] for s in client.get("/v1/platform/catalogue", params={"product": "marketplace"}, headers=OTHER).json()["skus"]} \
        == {"mkt-vector-db", "mkt-guard-model"}
    assert body["sla_documents"][0]["id"] == "managed-kubernetes"                         # C.7 SLA stub
    assert client.get("/v1/platform/catalogue").status_code == 401


def test_regions_listed(client):
    r = client.get("/v1/platform/regions", headers=ADMIN).json()
    assert r["default_region"] == "au-syd-1"
    assert {x["id"]: x["country"] for x in r["regions"]} == {"au-syd-1": "AU", "au-mel-1": "AU", "kr-sel-1": "KR"}


@pytest.mark.parametrize("edit,message", [
    (lambda s: s.replace("version: 1.0.0\ncurrency", "version: 1.0\ncurrency"), "version"),
    (lambda s: s.replace('list_price: "3.50"', 'list_price: "cheap"', 1), "list_price"),
    (lambda s: s.replace("regions: [au-syd-1, au-mel-1], list_price: \"3.50\"", "regions: [mars-1], list_price: \"3.50\"", 1), "unknown regions"),
    (lambda s: s.replace("gpu_fraction: 0.5", "gpu_fraction: 0.3"), "gpu_fraction"),
    (lambda s: s.replace("id: vm-h100-1x,", "id: inst-h200-1x,"), "duplicate sku"),
    (lambda s: s.replace("default_region: au-syd-1", "default_region: eu-par-1"), "default_region"),
    (lambda s: s + "\nsurprise: true\n", "Extra inputs"),
    (lambda s: s.replace("skus:\n", "skus: [\n", 1), "not valid YAML"),
])
def test_invalid_catalogue_refuses_to_load(edit, message):
    bad = edit(RAW.decode()).encode()
    assert bad != RAW
    with pytest.raises(cg.CatalogueError, match=message):
        cg.parse(bad)


def test_changed_catalogue_without_new_lock_refuses_to_load(tmp_path, monkeypatch):
    path = tmp_path / "skus.yaml"
    path.write_bytes(RAW.replace(b'list_price: "3.50"', b'list_price: "3.40"', 1))
    cg.lock_path(path).write_text(cg.checksum(RAW) + "  skus.yaml\n")                  # the old lock
    with pytest.raises(cg.CatalogueError, match="does not match the lock"):
        cg.load(path)
    cg.lock_path(path).write_text(cg.checksum(path.read_bytes()) + "\n")               # reviewed: lock updated
    assert cg.load(path).sku("k8s-h200-node").list_price == "3.40"


def test_start_up_fails_on_an_invalid_catalogue(tmp_path, monkeypatch):
    from app.products import platform
    path = tmp_path / "skus.yaml"
    path.write_bytes(b"version: 2\n")
    monkeypatch.setattr(config, "SKU_CATALOGUE_PATH", str(path))
    cg.set_catalogue(None)
    try:
        with pytest.raises(cg.CatalogueError):
            platform.register_usage()
    finally:
        cg.set_catalogue(None)


def test_publish_to_sku_studio_mock(client):
    assert client.get("/v1/internal/platform/catalogue/published", headers=OPERATOR).json()["in_step"] is False
    r = client.post("/v1/internal/platform/catalogue/publish", headers=OPERATOR)
    assert r.status_code == 200 and r.json()["version"] == cg.load().version and "vm-h100-half" in r.json()["skus"]
    client.post("/v1/internal/platform/catalogue/publish", headers=OPERATOR)
    assert len(cg.get_sku_adapter().history) == 1                                       # publishing is idempotent
    assert client.get("/v1/internal/platform/catalogue/published", headers=OPERATOR).json()["in_step"] is True
    assert client.post("/v1/internal/platform/catalogue/publish", headers=ADMIN).status_code == 403


def test_rafay_sku_studio_is_not_built(monkeypatch):
    monkeypatch.setattr(config, "SKU_ADAPTER", "rafay")
    cg._sku_adapter = None
    try:
        with pytest.raises(NotImplementedError, match="SKU Studio"):
            cg.get_sku_adapter().publish(cg.load())
    finally:
        cg._sku_adapter = None


def test_platform_skus_have_list_prices_in_the_mock_billing_platform(client):
    from app.adapters.billing import get_billing
    prices = {p.sku: p for p in get_billing().prices(None)}
    assert str(prices["gpu.H100.instance_preemptible"].unit_price) == "1.30"
    assert str(prices["gpu.H200.serving"].unit_price) == "3.50"                          # existing SKUs unchanged
