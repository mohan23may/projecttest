"""The published OpenAPI document (docs/api/openapi.json) matches the app, and the SDK only calls documented
operations (programme work package C.10)."""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SPEC = ROOT / "docs" / "api" / "openapi.json"
SDK = ROOT / "sdk" / "python" / "aicloud" / "client.py"


def test_committed_openapi_is_up_to_date():
    r = subprocess.run([sys.executable, str(ROOT / "api" / "scripts" / "export_openapi.py"), "--check"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_every_sdk_path_is_in_the_openapi_document():
    doc = json.loads(SPEC.read_text())
    assert doc["info"]["version"] and all(p.startswith("/v1/") or p == "/healthz" for p in doc["paths"])
    assert not any(p.startswith("/v1/dev/") for p in doc["paths"])          # development-only routes left out
    templates = [re.compile("^" + re.sub(r"\{[^}]+\}", "[^/]+", p) + "$") for p in doc["paths"]]
    used = set(re.findall(r'"(/[a-z][a-z0-9/_{}.\-]*)"', SDK.read_text()))
    used |= {re.sub(r"\{[^}]+\}", "x", p) for p in re.findall(r'f"(/[a-z][^"]*)"', SDK.read_text())}
    used = {re.sub(r"\{[^}]+\}", "x", p) for p in used if not p.startswith("/v1/chat")}
    missing = [p for p in used if not any(t.match("/v1" + p) for t in templates)]
    assert not missing, missing
