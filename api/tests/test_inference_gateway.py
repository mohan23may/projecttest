"""Gateway policy (A1.3), service tiers under overload (A1.17, test P7) and reserved throughput (A1.18, test P8).

The gateway mock enforces what the console pushes to it; the clock is injected so token buckets and the capacity
window are deterministic.
"""
from datetime import datetime, timezone

from app.adapters import metering as mt

from .conftest import ADMIN, DEV, OTHER
from .inference_helpers import BASE, OPERATOR, chat, clock, new_key, org_id, q, rival, signup  # noqa: F401

LLAMA = "llama-3.1-8b-instruct"


def put_policy(client, project, body, key_id=None, headers=ADMIN):
    path = f"{BASE}/policies/keys/{key_id}" if key_id else f"{BASE}/policies/project"
    return client.put(path, params=q(project), json=body, headers=headers)


def first_refusal(send, limit=50):
    for i in range(limit):
        r = send()
        if r.status_code != 200:
            return i, r
    return None, None


def test_requests_per_minute_with_refill(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    assert put_policy(client, project, {"requests_per_minute": 2}, key["id"]).status_code == 200
    assert chat(client, key).status_code == 200 and chat(client, key).status_code == 200
    r = chat(client, key)
    err = r.json()["error"]
    assert r.status_code == 429 and err["code"] == "rate_limit_exceeded" and err["limit"] == "requests_per_minute"
    assert err["scope"] == "key" and int(r.headers["Retry-After"]) == 30
    clock.advance(30)                       # one request's worth refills in 30 seconds at 2 per minute
    assert chat(client, key).status_code == 200
    assert chat(client, key).status_code == 429
    other = new_key(client, project, name="other")          # the limit is per key
    assert chat(client, other).status_code == 200


def test_tokens_per_minute(client, project, clock):
    signup(client, project)
    key = new_key(client, project)
    put_policy(client, project, {"tokens_per_minute": 25}, key["id"])
    n, r = first_refusal(lambda: chat(client, key))
    assert n == 3 and r.json()["error"]["limit"] == "tokens_per_minute"
    clock.advance(60)
    assert chat(client, key).status_code == 200


def test_project_rate_limit_spans_keys(client, project, clock):
    signup(client, project)
    a, b = new_key(client, project, name="a"), new_key(client, project, name="b")
    put_policy(client, project, {"requests_per_minute": 3})
    assert [chat(client, k).status_code for k in (a, b, a, b)] == [200, 200, 200, 429]


def test_token_budgets_per_key_and_project(client, project, clock):
    """Over-budget requests are refused with a clear code (A1.3 done-when)."""
    signup(client, project)
    key, spare = new_key(client, project, name="k"), new_key(client, project, name="spare")
    put_policy(client, project, {"token_budget": 15}, key["id"])
    n, r = first_refusal(lambda: chat(client, key))
    assert n == 2 and r.status_code == 429
    assert r.json()["error"]["code"] == "token_budget_exceeded" and r.json()["error"]["scope"] == "key"
    assert chat(client, spare).status_code == 200
    put_policy(client, project, {"token_budget": 40})
    n, r = first_refusal(lambda: chat(client, spare))
    assert r.json()["error"]["code"] == "token_budget_exceeded" and r.json()["error"]["scope"] == "project"
    # The budget is monthly: a new month starts with a fresh allowance.
    clock.t = datetime(2027, 1, 1, 0, 0, 1, tzinfo=timezone.utc).timestamp()
    assert chat(client, spare).status_code == 200


def test_approved_model_list(client, project, clock):
    """Unapproved requests are refused (A1.3 done-when)."""
    signup(client, project)
    key = new_key(client, project)
    put_policy(client, project, {"approved_models": [LLAMA]})
    assert chat(client, key).status_code == 200
    r = chat(client, key, model="qwen2.5-7b-instruct")
    assert r.status_code == 403 and r.json()["error"]["code"] == "model_not_approved"
    put_policy(client, project, {"approved_models": ["qwen2.5-7b-instruct"]}, key["id"])
    r = chat(client, key, model="qwen2.5-7b-instruct")
    assert r.status_code == 403                 # both the key's and the project's lists must allow it


def test_policy_permissions_audit_and_isolation(client, project, clock):
    from app import models
    from app.db import SessionLocal
    key = new_key(client, project)
    assert put_policy(client, project, {"requests_per_minute": 5}, headers=DEV).status_code == 403   # developers cannot manage
    assert put_policy(client, project, {"requests_per_minute": 5}, key["id"]).status_code == 200
    items = client.get(f"{BASE}/policies", params=q(project), headers=DEV).json()["items"]
    assert [(i["scope"], i["requests_per_minute"]) for i in items] == [("key", 5)]
    with SessionLocal() as db:
        assert db.query(models.AuditLog).filter_by(action="inference.policy.set").count() == 1
    # Tenant isolation: another organisation sees nothing and cannot address the key from its own project.
    assert client.get(f"{BASE}/policies", params=q(project), headers=OTHER).status_code == 404
    r = rival(client)
    rq = q(r["project"])
    assert client.get(f"{BASE}/policies", params=rq, headers=r["headers"]).json()["items"] == []
    assert client.put(f"{BASE}/policies/keys/{key['id']}", params=rq, json={"token_budget": 0}, headers=r["headers"]).status_code == 404
    assert client.delete(f"{BASE}/policies/keys/{key['id']}", params=rq, headers=r["headers"]).status_code == 404


def test_p7_priority_is_shed_last(client, project, clock):
    """P7: under rising load on one pool, Background is shed first, then Standard, and Priority last, each with a
    429 naming its tier. Priority and Background are metered under their own SKUs."""
    signup(client, project)
    key = new_key(client, project)
    pool = f"shared:{LLAMA}"
    assert client.put(f"/v1/internal/inference/pools/{pool}", params={"tokens_per_minute": 200}, headers=OPERATOR).status_code == 200
    first_shed: dict[str, int] = {}
    for round_ in range(30):
        for tier in ("background", "standard", "priority"):
            r = chat(client, key, service_tier=tier)
            if r.status_code == 429 and tier not in first_shed:
                err = r.json()["error"]
                assert err["code"] == "capacity_exceeded" and err["service_tier"] == tier
                assert err["shed_order"] == ["batch", "background", "standard", "priority"] and int(r.headers["Retry-After"]) >= 1
                first_shed[tier] = round_
            elif r.status_code not in (200, 429):
                raise AssertionError(r.text)
    assert first_shed["background"] < first_shed["standard"] < first_shed["priority"]
    clock.advance(61)                           # the window empties: background is admitted again
    assert chat(client, key, service_tier="background").status_code == 200
    assert chat(client, key, service_tier="turbo").json()["error"]["code"] == "invalid_service_tier"
    start, end = datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2026, 12, 31, tzinfo=timezone.utc)
    skus = {l.sku for l in mt.get_metering().token_usage(org_id(client), start, end).lines}
    assert {f"serverless.{LLAMA}.priority.input_tokens", f"serverless.{LLAMA}.background.output_tokens",
            f"serverless.{LLAMA}.input_tokens"} <= skus


def test_p8_reservation_holds_under_noisy_neighbour(client, project, clock):
    """P8: tenant B saturates the shared pool; tenant A's reserved throughput is unaffected."""
    a_key = new_key(client, project)
    res = client.post(f"{BASE}/reservations", params=q(project), json={"model": LLAMA, "tokens_per_minute": 10_000}, headers=DEV)
    assert res.status_code == 201, res.text
    b = rival(client)
    client.put(f"/v1/internal/inference/pools/shared:{LLAMA}", params={"tokens_per_minute": 300}, headers=OPERATOR)
    n, refused = first_refusal(lambda: chat(client, b["key"]), limit=100)
    assert refused is not None and refused.json()["error"]["code"] == "capacity_exceeded"   # B's burst fills the shared pool
    served = [chat(client, a_key) for _ in range(40)]                                       # A: 40 requests, ~400 tokens
    assert all(r.status_code == 200 for r in served)
    assert chat(client, b["key"]).status_code == 429                                         # B is still shed
    gw_records = __import__("app.adapters.gateway", fromlist=["x"]).get_gateway().token_records
    a_records = [r for r in gw_records if r["project_id"] == project["id"]]
    assert len(a_records) == 40 and {r["kind"] for r in a_records} == {"reserved"}
    # B cannot see, use or cancel A's reservation.
    assert client.get(f"{BASE}/reservations", params=q(b["project"]), headers=b["headers"]).json()["items"] == []
    assert client.delete(f"{BASE}/reservations/{res.json()['id']}", params=q(b["project"]), headers=b["headers"]).status_code == 404
    assert client.get(f"{BASE}/reservations", params=q(project), headers=OTHER).status_code == 404


def test_reservation_limit_capacity_and_billing(client, project, clock):
    key = new_key(client, project)
    r = client.post(f"{BASE}/reservations", params=q(project), json={"model": LLAMA, "tokens_per_minute": 2_000_000}, headers=DEV)
    assert r.status_code == 409 and r.json()["error"]["code"] == "insufficient_capacity"
    res = client.post(f"{BASE}/reservations", params=q(project), json={"model": LLAMA, "tokens_per_minute": 1000}, headers=DEV).json()
    # Beyond its reservation a project without serverless is refused with its own code (no spill-over to the pool).
    n, refused = first_refusal(lambda: chat(client, key), limit=200)
    assert refused.status_code == 429 and refused.json()["error"]["code"] == "reservation_exceeded"
    clock.advance(3600)
    client.delete(f"{BASE}/reservations/{res['id']}", params=q(project), headers=DEV)
    start, end = datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2026, 12, 31, tzinfo=timezone.utc)
    lines = [l for l in mt.get_metering().compute_usage(org_id(client), start, end).lines
             if l.sku == f"reserved.{LLAMA}.throughput"]
    assert sum(l.quantity for l in lines) == 3600 * 1.0       # 1 kTPM for one hour, in kTPM-seconds
    assert chat(client, key).json()["error"]["code"] == "serverless_not_enabled"   # cancelled: nothing reserved any more
