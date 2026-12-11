"""Token metering and reconciliation (A1.5; tests E6 and P10) and prompt caching (A1.14).

The gateway mock meters each request; the mock engine (MockServing) keeps its own token counters per resource, as
vLLM's Prometheus counters would. After the usage collector copies metering into the ledger, ledger tokens must equal
the endpoint-side counts for input, cached input and output tokens.
"""
from decimal import Decimal

from app import models
from app.db import SessionLocal

from .conftest import DEV, OTHER
from .inference_helpers import BASE, OPERATOR, bearer, chat, clock, collect, dedicated, new_key, org_id, q, signup  # noqa: F401

LLAMA = "llama-3.1-8b-instruct"
SYSTEM = "You are a careful assistant for a hospital. Answer in plain English and cite the policy section you used."


def conversation(client, key, model, question):
    return client.post(f"{BASE}/chat/completions", headers=bearer(key), json={
        "model": model, "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": question}]})


def traffic(client, project, clock):
    """Serverless, dedicated, playground, priority, Anthropic and embedding traffic across two days."""
    signup(client, project)
    ep = dedicated(client, project)
    key = new_key(client, project)
    for question in ("What is the visiting policy?", "What is the parking policy?", "What is the visiting policy?"):
        assert conversation(client, key, LLAMA, question).status_code == 200
        assert conversation(client, key, ep["model"], question).status_code == 200
    client.post("/v1/playground/chat", params=q(project), headers=DEV,
                json={"endpoint_id": ep["id"], "messages": [{"role": "user", "content": "playground hello"}]})
    assert chat(client, key, service_tier="priority").status_code == 200
    clock.advance(86400)                                       # the next UTC day
    client.post(f"{BASE}/anthropic/v1/messages", headers={"x-api-key": key["secret"]},
                json={"model": LLAMA, "max_tokens": 32, "system": SYSTEM, "messages": [{"role": "user", "content": "Parking?"}]})
    client.post(f"{BASE}/embeddings", headers=bearer(key), json={"model": "bge-m3", "input": ["one two three"]})
    return ep, key


def test_e6_p10_ledger_tokens_equal_endpoint_tokens(client, project, clock):
    ep, _ = traffic(client, project, clock)
    collect(client)
    r = client.get(f"{BASE}/reconciliation", params=q(project, **{"from": "2026-12-01T00:00:00Z", "to": "2026-12-31T00:00:00Z"}),
                   headers=DEV).json()
    assert r["matched"] is True, [x for x in r["rows"] if not x["matched"]]
    by = {(x["resource_id"], x["meter"]): x for x in r["rows"]}
    for resource in (ep["id"], f"serverless:{LLAMA}", "serverless:bge-m3"):
        for meter in ("input_tokens", "cache_read_input_tokens", "output_tokens"):
            assert (resource, meter) in by
    assert by[(ep["id"], "input_tokens")]["ledger"] > 0 and by[(f"serverless:{LLAMA}", "cache_read_input_tokens")]["ledger"] > 0
    assert by[(ep["id"], "cache_read_input_tokens")]["ledger"] > 0      # playground and data plane on the same endpoint

    # A ledger that drifts from the endpoint counts is reported, with the difference.
    with SessionLocal() as db:
        ev = db.query(models.UsageEvent).filter_by(resource_id=f"serverless:{LLAMA}", meter="output_tokens").first()
        ev.quantity = str(Decimal(ev.quantity) + 5)
        db.commit()
    r = client.get(f"{BASE}/reconciliation", params=q(project, **{"from": "2026-12-01T00:00:00Z", "to": "2026-12-31T00:00:00Z"}),
                   headers=DEV).json()
    bad = [x for x in r["rows"] if not x["matched"]]
    assert r["matched"] is False and [(x["meter"], x["difference"]) for x in bad] == [("output_tokens", 5)]

    # Operators reconcile a whole organisation; customers only their own project.
    op = client.get("/v1/internal/inference/reconciliation", params={"organisation_id": org_id(client),
                    "from": "2026-12-01T00:00:00Z", "to": "2026-12-31T00:00:00Z"}, headers=OPERATOR)
    assert op.status_code == 200 and op.json()["matched"] is False
    assert client.get(f"{BASE}/reconciliation", params=q(project), headers=OTHER).status_code == 404
    assert client.get("/v1/internal/inference/reconciliation", params={"organisation_id": "x"}).status_code == 403


def test_a1_14_prefix_cache_metered_and_priced_lower(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    first = conversation(client, key, LLAMA, "What is the visiting policy?").json()["usage"]
    second = conversation(client, key, LLAMA, "And the parking rules today?").json()["usage"]
    assert first["prompt_tokens_details"]["cached_tokens"] == 0
    cached = second["prompt_tokens_details"]["cached_tokens"]
    assert cached >= 16 and cached % 4 == 0                       # the shared system prompt, in whole cache blocks
    out = client.post(f"{BASE}/anthropic/v1/messages", headers={"x-api-key": key["secret"]},
                      json={"model": LLAMA, "max_tokens": 32, "system": SYSTEM,
                            "messages": [{"role": "user", "content": "What is the visiting policy?"}]}).json()
    assert out["usage"]["cache_read_input_tokens"] > 0

    collect(client)
    lines = client.get("/v1/usage", params=q(project, **{"from": "2026-12-01T00:00:00Z", "to": "2026-12-31T00:00:00Z"}),
                       headers=DEV).json()["lines"]
    price = {l["sku"]: l["unit_price"] for l in lines}
    assert price[f"serverless.{LLAMA}.cache_read_input_tokens"] < price[f"serverless.{LLAMA}.input_tokens"]
    qty = {l["sku"]: l["quantity"] for l in lines}
    assert qty[f"serverless.{LLAMA}.cache_read_input_tokens"] == cached + out["usage"]["cache_read_input_tokens"]

    stats = client.get(f"{BASE}/cache-stats", params=q(project, **{"from": "2026-12-01T00:00:00Z", "to": "2026-12-31T00:00:00Z"}),
                       headers=DEV).json()["items"]
    s = next(x for x in stats if x["resource_id"] == f"serverless:{LLAMA}")
    assert s["hit_rate"] == round(s["cache_read_input_tokens"] / s["prompt_tokens"], 4) and 0 < s["hit_rate"] < 1
    assert client.get(f"{BASE}/cache-stats", params=q(project), headers=OTHER).status_code == 404


def test_prefix_cache_is_per_deployment_and_keeps_no_text(client, project, clock):
    from app.adapters import serving as sv
    signup(client, project)
    ep = dedicated(client, project)
    key = new_key(client, project)
    conversation(client, key, LLAMA, "Question one?")
    r = conversation(client, key, ep["model"], "Question one?").json()   # another deployment: a cold cache
    assert r["usage"]["prompt_tokens_details"]["cached_tokens"] == 0
    stored = [h for hashes in sv.get_serving().prefix_cache.values() for h in hashes]
    assert stored and all(len(h) == 64 and "hospital" not in h for h in stored)


def test_cache_saving_is_priced_by_the_billing_adapter(client, project, clock):
    """`saved` = cached input tokens x (input price - cached input price), both from the BillingAdapter; null with a
    reason where the tokens carry no per-token price (a dedicated endpoint, billed by GPU time)."""
    from app.adapters.billing import get_billing
    ep, key = traffic(client, project, clock)
    collect(client)
    window = {"from": "2026-12-01T00:00:00Z", "to": "2026-12-31T00:00:00Z"}
    stats = {x["resource_id"]: x for x in client.get(f"{BASE}/cache-stats", params=q(project, **window), headers=DEV).json()["items"]}
    s = stats[f"serverless:{LLAMA}"]
    lines = client.get("/v1/usage", params=q(project, **window), headers=DEV).json()["lines"]
    cached_skus: dict[str, float] = {}
    for l in lines:
        if l["resource_id"] == f"serverless:{LLAMA}" and l["sku"].endswith(".cache_read_input_tokens"):
            cached_skus[l["sku"]] = cached_skus.get(l["sku"], 0) + l["quantity"]
    assert cached_skus and sum(cached_skus.values()) == s["cache_read_input_tokens"]
    billing, org = get_billing(), org_id(client)
    expected = Decimal("0")
    for sku, qty in cached_skus.items():
        pin = billing.price_for(org, sku.rsplit(".", 1)[0] + ".input_tokens")
        pc = billing.price_for(org, sku)
        expected += Decimal(qty) * (pin.unit_price / pin.units_per_pricing_unit - pc.unit_price / pc.units_per_pricing_unit)
    assert s["saved"] == float(expected.quantize(Decimal("0.000001"))) and s["saved"] > 0
    assert s["currency"] == "USD" and s["saved_reason"] is None
    d = stats[ep["id"]]
    if d["cache_read_input_tokens"]:
        assert d["saved"] is None and "GPU time" in d["saved_reason"]
