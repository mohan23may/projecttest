"""Inference measures at the gateway (docs/MEASUREMENTS.md): the mock engine's TTFT, inter-token gaps, TPOT and
end-to-end latency agree with one another; analytics report ITL and TPOT percentiles, output tokens per second per
request, goodput under the service-level objective in force (key, then tier, then project, then the default), and
cost per million tokens by model from the BillingAdapter; SLOs are isolated per organisation."""
from app.adapters.gateway_dataplane import ITL_BUCKETS_MS, mock_latency
from app.products.gateway.analytics import DEFAULT_SLO, hist_quantile, summarise

from .conftest import ADMIN, OTHER
from .test_gateway_guardrails import _project


def test_mock_timings_are_consistent():
    t = mock_latency(200, 0, 40, "standard")
    assert sum(t["itl_hist"]) == 39                                  # one gap between each pair of output tokens
    assert t["latency_ms"] > t["ttft_ms"] and t["tpot_us"] == (t["latency_ms"] - t["ttft_ms"]) * 1000 // 39
    assert 9_000 < t["tpot_us"] < 14_000                             # about 11 ms a token, stalls included
    slow = mock_latency(200, 0, 40, "background")
    assert slow["ttft_ms"] > t["ttft_ms"] and slow["tpot_us"] > t["tpot_us"]
    one = mock_latency(10, 0, 1, "standard")
    assert one["itl_hist"] is None and one["tpot_us"] is None and one["latency_ms"] == one["ttft_ms"]


def test_hist_quantile_interpolates_within_a_bucket():
    counts = [0] * (len(ITL_BUCKETS_MS) + 1)
    counts[ITL_BUCKETS_MS.index(12)] = 10                             # ten gaps in (10, 12] ms
    assert hist_quantile(0.5, counts) == 11.0 and hist_quantile(1.0, counts) == 12.0
    counts[-1] = 1
    assert hist_quantile(1.0, counts) == float(ITL_BUCKETS_MS[-1])
    assert hist_quantile(0.5, [0] * len(counts)) is None


def test_goodput_uses_the_most_specific_objective():
    recs = [{"ts": 0, "model": "m", "key_id": "k1", "service_tier": "standard", "ttft_ms": 300, "latency_ms": 700, "tpot_us": 20_000,
             "output_tokens": 21, "itl_hist": None},
            {"ts": 0, "model": "m", "key_id": "k2", "service_tier": "priority", "ttft_ms": 100, "latency_ms": 300, "tpot_us": 10_000,
             "output_tokens": 21, "itl_hist": None}]
    a = summarise(recs, [{"ts": 0, "model": "m", "key_id": "k1", "code": "rate_limit_exceeded"}], {}, {})
    assert a["totals"]["goodput"] == round(2 / 3, 4)                   # both meet the default; the refusal does not
    strict = {"ttft_ms": 200, "itl_ms": 15}
    a = summarise(recs, [], {}, {}, slo_for=lambda r: strict if r["key_id"] == "k1" else DEFAULT_SLO)
    assert a["totals"]["slo_met"] == 1 and a["totals"]["goodput"] == 0.5
    assert a["totals"]["p50_output_tps"] == 30.0 and a["totals"]["p95_tpot_ms"] == 20.0


def _traffic(client, name):
    p = _project(client, name)
    key = client.post(f"/v1/api-keys?project_id={p}", json={"name": "web-app"}, headers=ADMIN).json()
    model = client.get("/v1/inference/serverless/models").json()["items"][0]["model"]
    h = {"Authorization": f"Bearer {key['secret']}"}
    for i, text in enumerate(["How do I order a card?", "What are the fees for a transfer abroad?", "How long does a transfer take?"]):
        r = client.post("/v1/inference/chat/completions", headers=h, json={"model": model, "service_tier": "priority" if i == 1 else "standard",
                                                                            "messages": [{"role": "user", "content": text}]})
        assert r.status_code == 200, r.text
    return p, key, model


def test_analytics_report_inference_measures_and_cost(client):
    p, _, model = _traffic(client, "gw-measures")
    a = client.get(f"/v1/gateway/analytics?project_id={p}", headers=ADMIN).json()
    t = a["totals"]
    assert t["requests"] == 3 and t["goodput"] == 1.0 and t["slo_met"] == 3          # the default objective is loose
    assert t["p50_ttft_ms"] <= t["p95_ttft_ms"] <= t["p95_latency_ms"]
    assert 0 < t["p50_itl_ms"] <= t["p95_itl_ms"] and 0 < t["p50_tpot_ms"] <= t["p95_tpot_ms"] and t["p50_output_tps"] > 0
    assert a["slo"]["default"]["ttft_ms"] == DEFAULT_SLO["ttft_ms"] and a["slo"]["project"] is None
    m = next(x for x in a["by_model"] if x["model"] == model)
    assert m["cost_basis"] == "token_prices" and float(m["cost_per_million_tokens"]) > 0 and m["currency"]


def test_slo_precedence_and_validation(client):
    p, key, _ = _traffic(client, "gw-slo")
    r = client.put(f"/v1/gateway/slo?project_id={p}", json={"scope": "project", "ttft_ms": 10, "itl_ms": 1}, headers=ADMIN)
    assert r.status_code == 200 and r.json()["project"]["ttft_ms"] == 10
    assert client.get(f"/v1/gateway/analytics?project_id={p}", headers=ADMIN).json()["totals"]["goodput"] == 0.0
    r = client.put(f"/v1/gateway/slo?project_id={p}", json={"scope": "tier", "ref": "priority", "ttft_ms": 5000, "itl_ms": 500}, headers=ADMIN)
    assert r.json()["tiers"][0]["tier"] == "priority"
    a = client.get(f"/v1/gateway/analytics?project_id={p}", headers=ADMIN).json()
    assert a["totals"]["slo_met"] == 1 and next(x for x in a["by_tier"] if x["tier"] == "priority")["goodput"] == 1.0
    r = client.put(f"/v1/gateway/slo?project_id={p}", json={"scope": "key", "ref": key["id"], "ttft_ms": 5000, "itl_ms": 500}, headers=ADMIN)
    assert r.json()["keys"][0]["key"] == "web-app"
    assert client.get(f"/v1/gateway/analytics?project_id={p}", headers=ADMIN).json()["totals"]["goodput"] == 1.0
    assert client.put(f"/v1/gateway/slo?project_id={p}", json={"scope": "tier", "ref": "turbo", "ttft_ms": 100, "itl_ms": 10},
                      headers=ADMIN).status_code == 422
    assert client.put(f"/v1/gateway/slo?project_id={p}", json={"scope": "key", "ref": "nope", "ttft_ms": 100, "itl_ms": 10},
                      headers=ADMIN).status_code == 404
    assert client.put(f"/v1/gateway/slo?project_id={p}", json={"scope": "project", "ttft_ms": 1, "itl_ms": 10},
                      headers=ADMIN).status_code == 422
    r = client.delete(f"/v1/gateway/slo?project_id={p}&scope=key&ref={key['id']}", headers=ADMIN)
    assert r.status_code == 200 and r.json()["keys"] == []
    assert client.delete(f"/v1/gateway/slo?project_id={p}&scope=key&ref={key['id']}", headers=ADMIN).status_code == 404


def test_slo_tenant_isolation(client):
    p, _, _ = _traffic(client, "gw-slo-iso")
    client.put(f"/v1/gateway/slo?project_id={p}", json={"scope": "project", "ttft_ms": 500, "itl_ms": 50}, headers=ADMIN)
    assert client.get(f"/v1/gateway/slo?project_id={p}", headers=OTHER).status_code == 404
    assert client.put(f"/v1/gateway/slo?project_id={p}", json={"scope": "project", "ttft_ms": 500, "itl_ms": 50},
                      headers=OTHER).status_code == 404
    assert client.delete(f"/v1/gateway/slo?project_id={p}&scope=project", headers=OTHER).status_code == 404
    other = client.post("/v1/projects", json={"name": "gw-other", "environment": "development", "services": ["inference", "serverless"],
                                              "gpu_quota": 0}, headers=OTHER)
    if other.status_code == 201:
        assert client.get(f"/v1/gateway/slo?project_id={other.json()['id']}", headers=OTHER).json()["project"] is None
