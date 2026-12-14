"""Commercial profiles: the commercial team sets each customer's offer and usage tiers; a second person approves; the
gateway enforces only the approved profile; customers read only their own organisation's profile."""
from .conftest import ADMIN
from .inference_helpers import chat, clock, new_key, org_id, rival, signup  # noqa: F401
from .platform_util import OPERATOR

SALES = {**OPERATOR, "X-Operator-Name": "sales.lead"}
APPROVER = {**OPERATOR, "X-Operator-Name": "commercial.director"}
PROFILE = {"offer": "growth", "allowed_tiers": ["standard", "batch", "background"], "monthly_token_commit_millions": 500,
           "billing_plan_ref": "plan-growth-2027"}


def _org_and_project(client, project):
    return org_id(client), project


def test_operator_routes_need_the_operator_key(client):
    assert client.get("/v1/internal/commercial/accounts").status_code in (401, 403)
    assert client.get("/v1/internal/commercial/accounts", headers=ADMIN).status_code in (401, 403)


def test_propose_then_a_different_person_approves(client, project):
    org, _ = _org_and_project(client, project)
    r = client.put(f"/v1/internal/commercial/accounts/{org}", json=PROFILE, headers=SALES)
    assert r.status_code == 200 and r.json()["status"] == "pending_approval" and r.json()["approved"] is None
    same = client.post(f"/v1/internal/commercial/accounts/{org}/approve", headers=SALES)
    assert same.status_code == 409 and "same_person" in same.text
    ok = client.post(f"/v1/internal/commercial/accounts/{org}/approve", headers=APPROVER).json()
    assert ok["status"] == "approved" and ok["version"] == 1 and ok["approved"]["allowed_tiers"] == ["batch", "background", "standard"]
    assert ok["approved_by"] == "dev-operator:commercial.director"
    listed = client.get("/v1/internal/commercial/accounts", headers=OPERATOR).json()
    row = next(i for i in listed["items"] if i["organisation_id"] == org)
    assert row["status"] == "approved" and "usage" in row


def test_validation(client, project):
    org, _ = _org_and_project(client, project)
    assert client.put(f"/v1/internal/commercial/accounts/{org}", json={**PROFILE, "offer": "gold"}, headers=SALES).status_code == 422
    assert client.put(f"/v1/internal/commercial/accounts/{org}", json={**PROFILE, "allowed_tiers": ["priority"]}, headers=SALES).status_code == 422
    assert client.put(f"/v1/internal/commercial/accounts/{org}", json={**PROFILE, "allowed_tiers": ["standard", "turbo"]}, headers=SALES).status_code == 422
    assert client.post(f"/v1/internal/commercial/accounts/{org}/approve", headers=APPROVER).status_code == 409


def test_reject_keeps_the_approved_profile(client, project):
    org, _ = _org_and_project(client, project)
    client.put(f"/v1/internal/commercial/accounts/{org}", json=PROFILE, headers=SALES)
    client.post(f"/v1/internal/commercial/accounts/{org}/approve", headers=APPROVER)
    client.put(f"/v1/internal/commercial/accounts/{org}", json={**PROFILE, "allowed_tiers": ["standard", "priority"]}, headers=SALES)
    r = client.post(f"/v1/internal/commercial/accounts/{org}/reject", headers=APPROVER).json()
    assert r["status"] == "approved" and r["pending"] is None and "priority" not in r["approved"]["allowed_tiers"]


def test_gateway_enforces_only_the_approved_tiers(client, project, clock):
    org, project = _org_and_project(client, project)
    signup(client, project)
    key = new_key(client, project)
    assert chat(client, key, service_tier="priority").status_code == 200   # no profile: all open
    client.put(f"/v1/internal/commercial/accounts/{org}", json=PROFILE, headers=SALES)
    assert chat(client, key, service_tier="priority").status_code == 200   # pending is not enforced
    client.post(f"/v1/internal/commercial/accounts/{org}/approve", headers=APPROVER)
    r = chat(client, key, service_tier="priority")
    assert r.status_code == 403 and r.json()["error"]["code"] == "tier_not_in_plan"
    assert chat(client, key, service_tier="background").status_code == 200


def test_customer_reads_only_its_own_profile(client, project):
    org, project = _org_and_project(client, project)
    pid = project["id"]
    assert client.get(f"/v1/commercial/profile?project_id={pid}", headers=ADMIN).json()["status"] == "not_set"
    client.put(f"/v1/internal/commercial/accounts/{org}", json=PROFILE, headers=SALES)
    client.post(f"/v1/internal/commercial/accounts/{org}/approve", headers=APPROVER)
    mine = client.get(f"/v1/commercial/profile?project_id={pid}", headers=ADMIN).json()
    assert mine["offer"] == "growth" and mine["allowed_tiers"] == ["batch", "background", "standard"]
    # A user of another organisation cannot read it (tenant isolation).
    other = rival(client)
    assert client.get(f"/v1/commercial/profile?project_id={pid}", headers=other["headers"]).status_code in (403, 404)
    theirs = client.get(f"/v1/commercial/profile?project_id={other['project']['id']}", headers=other["headers"]).json()
    assert theirs["status"] == "not_set"
