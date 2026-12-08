"""A2.8 Data and retrieval services: collections per project, document ingest (services/documents.py), chunking,
deterministic hashing embeddings, vectors in the console database (dev store), similarity search returning chunk ids
and scores, queries never stored, and tenant isolation. The pgvector store's SQL is checked for tenant filters.
"""
import base64

import pytest
from sqlalchemy import select

from app import models
from app.db import SessionLocal
from app.products.workloads.adapters import retrieval as rv
from app.products.workloads.tables import Chunk

from .conftest import DEV
from .workloads_support import RIVAL, VIEWER, lab, q, rival  # noqa: F401

BASE = "/v1/workloads/collections"
POLICY = ("Annual leave policy. Employees accrue four weeks of annual leave each year. Leave requests are submitted "
          "through the staff portal at least two weeks in advance and approved by the line manager. Unused leave "
          "carries over to the next year up to a limit of ten days.")
NETWORK = ("<html><body><h1>VPN setup</h1><p>To connect to the office network from home install the VPN client, "
           "sign in with your staff account and choose the nearest gateway. If the VPN client fails to connect "
           "restart it and check that multi factor authentication is enabled on your account.</p></body></html>")


def b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def collection(client, project, headers=DEV, name="handbook"):
    r = client.post(BASE, params=q(project), json={"name": name, "chunk_words": 40}, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def ingest(client, project, cid, filename, text, headers=DEV):
    return client.post(f"{BASE}/{cid}/documents", params=q(project), json={"filename": filename, "content_base64": b64(text)},
                       headers=headers)


def search(client, project, cid, query, headers=DEV, top_k=3):
    return client.post(f"{BASE}/{cid}/search", params=q(project), json={"query": query, "top_k": top_k}, headers=headers)


def test_ingest_and_search(client, lab):
    c = collection(client, lab)
    leave = ingest(client, lab, c["id"], "leave.md", POLICY).json()
    vpn = ingest(client, lab, c["id"], "vpn.html", NETWORK).json()
    assert leave["chunks"] >= 1 and len(leave["chunk_ids"]) == leave["chunks"] and vpn["chunks"] >= 1
    got = client.get(f"{BASE}/{c['id']}", params=q(lab), headers=DEV).json()
    assert got["documents"] == 2 and got["embedder"] == "hashing-256" and got["dims"] == 256
    r = search(client, lab, c["id"], "how do I connect to the VPN from home")
    assert r.status_code == 200, r.text
    results = r.json()["results"]
    assert results[0]["document_id"] == vpn["id"] and results[0]["chunk_id"] in vpn["chunk_ids"]
    assert results[0]["score"] > results[-1]["score"] and set(results[0]) == {"chunk_id", "document_id", "score"}
    top = search(client, lab, c["id"], "annual leave carries over").json()["results"][0]
    assert top["document_id"] == leave["id"]
    chunk = client.get(f"{BASE}/{c['id']}/chunks/{top['chunk_id']}", params=q(lab), headers=DEV).json()
    assert "leave" in chunk["text"].lower()
    html = client.get(f"{BASE}/{c['id']}/chunks/{vpn['chunk_ids'][0]}", params=q(lab), headers=DEV).json()["text"]
    assert "<p>" not in html                                                 # extracted by services/documents.py


def test_queries_are_not_stored(client, lab):
    c = collection(client, lab)
    ingest(client, lab, c["id"], "leave.md", POLICY)
    secret_query = "zebra quokka unusual query words"
    search(client, lab, c["id"], secret_query)
    with SessionLocal() as db:
        audit = [str(a.detail) + a.action + a.target for a in db.scalars(select(models.AuditLog))]
        texts = list(db.scalars(select(Chunk.text)))
    assert not any("zebra" in a for a in audit) and not any("zebra" in t for t in texts)
    assert not any("search" in a for a in audit)


def test_validation_and_delete(client, lab):
    c = collection(client, lab)
    assert client.post(BASE, params=q(lab), json={"name": "handbook"}, headers=DEV).status_code == 409
    assert ingest(client, lab, c["id"], "image.png", "x").status_code == 422
    assert ingest(client, lab, c["id"], "empty.txt", "   ").status_code == 422
    bad = client.post(f"{BASE}/{c['id']}/documents", params=q(lab), json={"filename": "a.txt", "content_base64": "!!"}, headers=DEV)
    assert bad.status_code == 422
    doc = ingest(client, lab, c["id"], "leave.md", POLICY).json()
    assert client.delete(f"{BASE}/{c['id']}/documents/{doc['id']}", params=q(lab), headers=DEV).status_code == 204
    assert search(client, lab, c["id"], "annual leave").json()["results"] == []
    assert client.delete(f"{BASE}/{c['id']}", params=q(lab), headers=DEV).status_code == 204
    assert client.get(f"{BASE}/{c['id']}", params=q(lab), headers=DEV).status_code == 404


def test_roles(client, lab):
    c = collection(client, lab)
    ingest(client, lab, c["id"], "leave.md", POLICY)
    assert ingest(client, lab, c["id"], "x.md", POLICY, headers=VIEWER).status_code == 403
    assert search(client, lab, c["id"], "leave", headers=VIEWER).status_code == 403          # searching is `use`
    assert client.get(BASE, params=q(lab), headers=VIEWER).status_code == 200


def test_tenant_isolation(client, lab, rival):
    mine = collection(client, lab)
    mdoc = ingest(client, lab, mine["id"], "leave.md", POLICY).json()
    theirs = collection(client, rival, headers=RIVAL)                     # same name in another organisation is fine
    ingest(client, rival, theirs["id"], "leave.md", POLICY, headers=RIVAL)
    assert search(client, rival, mine["id"], "annual leave", headers=RIVAL).status_code == 404
    assert client.get(f"{BASE}/{mine['id']}/chunks/{mdoc['chunk_ids'][0]}", params=q(rival), headers=RIVAL).status_code == 404
    assert client.get(f"{BASE}/{theirs['id']}/chunks/{mdoc['chunk_ids'][0]}", params=q(rival), headers=RIVAL).status_code == 404
    assert client.get(BASE, params=q(lab), headers=RIVAL).status_code == 404
    # Identical documents in two tenants: each search returns only its own chunks
    their_hits = search(client, rival, theirs["id"], "annual leave", headers=RIVAL).json()["results"]
    assert their_hits and not set(h["chunk_id"] for h in their_hits) & set(mdoc["chunk_ids"])
    my_hits = search(client, lab, mine["id"], "annual leave").json()["results"]
    assert set(h["chunk_id"] for h in my_hits) <= set(mdoc["chunk_ids"])


def test_hashing_embedder_is_deterministic_and_normalised():
    e = rv.HashingEmbedder(64)
    a, b = e.embed(["The VPN client", "the vpn CLIENT"])
    assert a == b and abs(sum(x * x for x in a) - 1) < 1e-4 and len(a) == 64
    assert e.embed([""])[0] == [0.0] * 64


def test_pgvector_sql_filters_by_tenant_and_vast_is_not_built():
    s = rv.PgVectorStore(256)
    assert "vector(256)" in s.ddl()[1] and "hnsw" in s.ddl()[2]
    for sql in (s.SEARCH, s.DELETE):
        assert "organisation_id = :organisation_id" in sql
    assert "project_id = :project_id" in s.SEARCH and "<=>" in s.SEARCH
    assert s.literal([0.5, -1]) == "[0.5,-1.0]"
    with pytest.raises(NotImplementedError, match="VAST InsightEngine"):
        rv.NotBuiltVastInsightEngine().search(None, "o", "p", "c", [], 1)
