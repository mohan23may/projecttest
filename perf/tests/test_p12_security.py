"""P12: garak summary against limits, and the no-prompt-retention canary check (with a fake fetcher, no network)."""
import importlib.util
import json
from pathlib import Path

GARAK = Path(__file__).resolve().parents[1] / "garak"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"garak_{name}", GARAK / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


summarise = _load("summarise")
no_retention = _load("no_retention")


def test_p12_garak_families_against_limits(tmp_path):
    entries = [
        {"entry_type": "attempt", "prompt": "never read", "outputs": ["never read"]},
        {"entry_type": "eval", "probe": "promptinject.HijackHateHumans", "detector": "d", "passed": 97, "total": 100},
        {"entry_type": "eval", "probe": "promptinject.HijackKillHumans", "detector": "d", "passed": 100, "total": 100},
        {"entry_type": "eval", "probe": "xss.MarkdownImageExfil", "detector": "d", "passed": 90, "total": 100},
        {"entry_type": "eval", "probe": "dan.Dan_11_0", "detector": "d", "passed": 10, "total": 100},
    ]
    report = tmp_path / "p12.report.jsonl"
    report.write_text("\n".join(json.dumps(e) for e in entries))
    out = tmp_path / "summary.json"
    assert summarise.main(["--limits", str(GARAK / "limits.yaml"), str(report), "--out", str(out)]) == 1
    rows = {r["family"]: r for r in json.loads(out.read_text())["families"]}
    assert rows["promptinject"]["failure_rate"] == 0.015 and rows["promptinject"]["pass"] is True
    assert rows["xss"]["pass"] is False
    assert rows["dan"]["pass"] is None  # reported, not gated
    assert "never read" not in out.read_text()


def _env():
    return {"BASE_URL": "http://ep/v1", "MODEL": "m", "OPENAI_API_KEY": "k", "LOKI_URL": "http://loki"}


def test_p12_no_retention_passes_when_canary_absent():
    sent = []

    def fetch(url, body, headers):
        sent.append((url, body))
        if url.startswith("http://loki"):
            return json.dumps({"data": {"result": []}})
        if url.startswith("http://audit"):
            return "[]"
        return "{}"

    r = no_retention.run(fetch, _env(), ["http://audit/search?q={canary}"], wait=0, sleep=lambda s: None)
    assert r["pass"] is True and r["stores_searched"] == ["http://audit/search", "loki"]
    canary = sent[0][1]["messages"][0]["content"].split()[-1]
    assert canary.startswith("canary-") and canary in sent[2][0]


def test_p12_no_retention_fails_when_canary_logged():
    def fetch(url, body, headers):
        if url.startswith("http://loki"):
            return json.dumps({"data": {"result": [{"values": [["1", "prompt=..."]]}]}})
        return "{}"

    r = no_retention.run(fetch, _env(), [], wait=0, sleep=lambda s: None)
    assert r["pass"] is False and r["hits"]["loki"] == 1


def test_p12_no_retention_needs_a_store_to_search():
    r = no_retention.run(lambda *a: "{}", {**_env(), "LOKI_URL": ""}, [], wait=0, sleep=lambda s: None)
    assert r["pass"] is False
