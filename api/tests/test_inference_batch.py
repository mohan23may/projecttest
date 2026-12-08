"""Batch inference (A1.9; test E11): a job over a JSONL file runs on spare capacity, completes within its window,
writes an output file with one result per line, and is billed at the batch rate."""
import json
from decimal import Decimal

from app.adapters import billing as bl

from .conftest import DEV
from .inference_helpers import BASE, OPERATOR, bearer, clock, collect, new_key, org_id, q, rival, signup  # noqa: F401

LLAMA = "llama-3.1-8b-instruct"
WINDOW = {"from": "2026-12-01T00:00:00Z", "to": "2026-12-31T00:00:00Z"}


def jsonl(lines):
    return ("\n".join(json.dumps(l) for l in lines) + "\n").encode()


def request_line(i, model=LLAMA, text=None):
    return {"custom_id": f"req-{i}", "method": "POST", "url": "/v1/chat/completions",
            "body": {"model": model, "messages": [{"role": "user", "content": text or f"Summarise record {i} please"}]}}


def upload(client, key, data):
    return client.post(f"{BASE}/files", headers=bearer(key), files={"file": ("input.jsonl", data, "application/jsonl")},
                       data={"purpose": "batch"})


def start(client, key, lines):
    f = upload(client, key, jsonl(lines))
    assert f.status_code == 200, f.text
    b = client.post(f"{BASE}/batches", headers=bearer(key),
                    json={"input_file_id": f.json()["id"], "endpoint": "/v1/chat/completions", "completion_window": "24h"})
    assert b.status_code == 200, b.text
    return b.json()


def test_e11_batch_completes_in_window_and_is_billed_at_batch_rate(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    lines = [request_line(i) for i in range(3)] + [request_line(9, model="no-such-model")]
    b = start(client, key, lines)
    assert b["status"] == "in_progress" and b["expires_at"] - b["created_at"] == 86400
    assert b["request_counts"] == {"total": 4, "completed": 0, "failed": 0}

    clock.advance(30)                         # still waiting for spare capacity
    assert client.get(f"{BASE}/batches/{b['id']}", headers=bearer(key)).json()["status"] == "in_progress"
    clock.advance(90)
    done = client.get(f"{BASE}/batches/{b['id']}", headers=bearer(key)).json()
    assert done["status"] == "completed" and done["request_counts"] == {"total": 4, "completed": 3, "failed": 1}
    assert done["completed_at"] - done["created_at"] <= 86400         # within its stated window

    out = client.get(f"{BASE}/files/{done['output_file_id']}/content", headers=bearer(key)).text.splitlines()
    results = [json.loads(l) for l in out]
    assert [r["custom_id"] for r in results] == ["req-0", "req-1", "req-2"]
    assert all(r["response"]["status_code"] == 200 and r["response"]["body"]["object"] == "chat.completion" for r in results)
    errors = [json.loads(l) for l in client.get(f"{BASE}/files/{done['error_file_id']}/content", headers=bearer(key)).text.splitlines()]
    assert errors[0]["custom_id"] == "req-9" and errors[0]["response"]["status_code"] == 404
    meta = client.get(f"{BASE}/files/{done['output_file_id']}", headers=bearer(key)).json()
    assert meta["purpose"] == "batch_output" and meta["bytes"] > 0

    collect(client)
    usage = client.get("/v1/usage", params=q(project, **WINDOW), headers=DEV).json()["lines"]
    batch_lines = [l for l in usage if l["resource_id"] == b["id"]]
    assert {l["sku"] for l in batch_lines} == {f"batch.{LLAMA}.input_tokens", f"batch.{LLAMA}.output_tokens"}
    org = org_id(client)
    for l in batch_lines:
        standard = bl.get_billing().price_for(org, l["sku"].replace("batch.", "serverless.", 1)).unit_price
        assert Decimal(str(l["unit_price"])) == standard * Decimal("0.5")          # the batch rate
        assert l["amount"] == float((Decimal(str(l["quantity"])) / 1_000_000 * Decimal(str(l["unit_price"]))).quantize(Decimal("0.000001")))
    rec = client.get(f"{BASE}/reconciliation", params=q(project, **WINDOW), headers=DEV).json()
    assert rec["matched"] is True and any(r["resource_id"] == b["id"] for r in rec["rows"])


def test_batch_waits_for_spare_capacity_and_expires(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    client.put(f"/v1/internal/inference/pools/shared:{LLAMA}", params={"tokens_per_minute": 0}, headers=OPERATOR)
    b = start(client, key, [request_line(0)])
    clock.advance(3600)
    assert client.get(f"{BASE}/batches/{b['id']}", headers=bearer(key)).json()["status"] == "in_progress"
    client.put(f"/v1/internal/inference/pools/shared:{LLAMA}", params={"tokens_per_minute": 1_000_000}, headers=OPERATOR)
    b2 = start(client, key, [request_line(1)])
    clock.advance(86400)
    first = client.get(f"{BASE}/batches/{b['id']}", headers=bearer(key)).json()
    assert first["status"] == "completed"               # capacity came back before its window ended
    client.put(f"/v1/internal/inference/pools/shared:{LLAMA}", params={"tokens_per_minute": 0}, headers=OPERATOR)
    b3 = start(client, key, [request_line(2)])
    clock.advance(86401)
    late = client.get(f"{BASE}/batches/{b3['id']}", headers=bearer(key)).json()
    assert late["status"] == "expired" and late["output_file_id"] is None and late["request_counts"]["completed"] == 0
    assert b2["id"] in [x["id"] for x in client.get(f"{BASE}/batches", headers=bearer(key)).json()["data"]]


def test_batch_validation_and_cancel(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    r = upload(client, key, b'{"custom_id": "a", "method": "GET", "url": "/v1/chat/completions", "body": {}}\n')
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_batch_file"
    r = upload(client, key, jsonl([request_line(0), request_line(0)]))
    assert "repeats custom_id" in r.json()["error"]["message"]
    f = upload(client, key, jsonl([request_line(0)])).json()
    r = client.post(f"{BASE}/batches", headers=bearer(key), json={"input_file_id": f["id"], "endpoint": "/v1/embeddings"})
    assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_batch_file"
    r = client.post(f"{BASE}/batches", headers=bearer(key), json={"input_file_id": f["id"], "endpoint": "/v1/chat/completions",
                                                                 "completion_window": "1h"})
    assert r.status_code == 400
    b = start(client, key, [request_line(0)])
    c = client.post(f"{BASE}/batches/{b['id']}/cancel", headers=bearer(key)).json()
    assert c["status"] == "cancelled" and c["cancelled_at"] is not None


def test_batch_and_file_tenant_isolation(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    b = start(client, key, [request_line(0)])
    r = rival(client)
    assert client.get(f"{BASE}/batches/{b['id']}", headers=bearer(r["key"])).status_code == 404
    assert client.post(f"{BASE}/batches/{b['id']}/cancel", headers=bearer(r["key"])).status_code == 404
    assert client.get(f"{BASE}/files/{b['input_file_id']}", headers=bearer(r["key"])).status_code == 404
    assert client.get(f"{BASE}/files/{b['input_file_id']}/content", headers=bearer(r["key"])).status_code == 404
    assert client.get(f"{BASE}/batches", headers=bearer(r["key"])).json()["data"] == []
    other_key = new_key(client, project, name="second")          # another key of the same project sees the project's batches
    assert client.get(f"{BASE}/batches/{b['id']}", headers=bearer(other_key)).status_code == 200
