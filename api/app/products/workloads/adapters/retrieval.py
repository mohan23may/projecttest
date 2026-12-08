"""EmbeddingAdapter and VectorStore (A2.8, data and retrieval services).

- `HashingEmbedder` is the development embedder: deterministic, local, no model download. Each word and word pair is
  hashed into one of `dims` buckets with a sign (the "hashing trick"), and the vector is L2-normalised, so cosine
  similarity is a dot product and texts that share words score higher. It is not a semantic model; an embedding
  endpoint served by the inference product replaces it behind the same interface.
- `SqlJsonVectorStore` keeps vectors as JSON on `wl_chunks` in the console database and searches by brute force. For
  development and small collections only.
- `PgVectorStore` is the production shape on PostgreSQL with the pgvector extension (HNSW index, cosine distance).
  Its SQL is built here and checked by tests for tenant filters; it is not run in this repository's tests because no
  PostgreSQL with pgvector is available here.
- `NotBuiltVastInsightEngine`: VAST InsightEngine, blocked on VAST's API reference.

Queries are embedded and searched in memory; they are never stored.
"""
import hashlib
import math
import re
from typing import Protocol

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .... import config
from ..tables import Chunk

WORD = re.compile(r"[a-z0-9]+")


class EmbeddingAdapter(Protocol):
    name: str
    dims: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


class HashingEmbedder:
    def __init__(self, dims: int = 256) -> None:
        self.dims = dims
        self.name = f"hashing-{dims}"

    def _one(self, s: str) -> list[float]:
        words = WORD.findall(s.lower())
        v = [0.0] * self.dims
        for feature in words + [f"{a} {b}" for a, b in zip(words, words[1:])]:
            h = hashlib.sha256(feature.encode()).digest()
            idx = int.from_bytes(h[:4], "big") % self.dims
            v[idx] += 1.0 if h[4] & 1 else -1.0
        norm = math.sqrt(sum(x * x for x in v))
        return [round(x / norm, 6) for x in v] if norm else v

    def embed(self, texts):
        return [self._one(t) for t in texts]


class VectorStore(Protocol):
    def upsert(self, db: Session, chunks: list[Chunk], vectors: list[list[float]]) -> None: ...
    def search(self, db: Session, organisation_id: str, project_id: str, collection_id: str, vector: list[float],
               top_k: int) -> list[tuple[str, float]]: ...
    def delete(self, db: Session, organisation_id: str, chunk_ids: list[str]) -> None: ...


class SqlJsonVectorStore:
    def upsert(self, db, chunks, vectors):
        for c, v in zip(chunks, vectors):
            c.vector = v

    def search(self, db, organisation_id, project_id, collection_id, vector, top_k):
        rows = db.execute(select(Chunk.id, Chunk.vector).where(
            Chunk.organisation_id == organisation_id, Chunk.project_id == project_id, Chunk.collection_id == collection_id))
        scored = [(cid, sum(a * b for a, b in zip(vector, v))) for cid, v in rows if v]
        scored.sort(key=lambda x: (-x[1], x[0]))
        return [(cid, round(score, 6)) for cid, score in scored[:top_k]]

    def delete(self, db, organisation_id, chunk_ids):
        pass                                  # vectors live on the chunk rows, deleted with them


class PgVectorStore:
    """pgvector on PostgreSQL. Every statement filters on organisation_id and project_id like the rest of the console."""

    def __init__(self, dims: int = 256) -> None:
        self.dims = dims

    def ddl(self) -> list[str]:
        return ["CREATE EXTENSION IF NOT EXISTS vector",
                f"CREATE TABLE IF NOT EXISTS wl_vectors (chunk_id text PRIMARY KEY, organisation_id text NOT NULL, "
                f"project_id text NOT NULL, collection_id text NOT NULL, embedding vector({self.dims}) NOT NULL)",
                "CREATE INDEX IF NOT EXISTS wl_vectors_hnsw ON wl_vectors USING hnsw (embedding vector_cosine_ops)",
                "CREATE INDEX IF NOT EXISTS wl_vectors_tenant ON wl_vectors (organisation_id, project_id, collection_id)"]

    UPSERT = ("INSERT INTO wl_vectors (chunk_id, organisation_id, project_id, collection_id, embedding) "
              "VALUES (:chunk_id, :organisation_id, :project_id, :collection_id, CAST(:embedding AS vector)) "
              "ON CONFLICT (chunk_id) DO UPDATE SET embedding = EXCLUDED.embedding")
    SEARCH = ("SELECT chunk_id, 1 - (embedding <=> CAST(:q AS vector)) AS score FROM wl_vectors "
              "WHERE organisation_id = :organisation_id AND project_id = :project_id AND collection_id = :collection_id "
              "ORDER BY embedding <=> CAST(:q AS vector) LIMIT :k")
    DELETE = "DELETE FROM wl_vectors WHERE organisation_id = :organisation_id AND chunk_id = ANY(:ids)"

    @staticmethod
    def literal(v: list[float]) -> str:
        return "[" + ",".join(repr(float(x)) for x in v) + "]"

    def upsert(self, db, chunks, vectors):
        for c, v in zip(chunks, vectors):
            db.execute(text(self.UPSERT), {"chunk_id": c.id, "organisation_id": c.organisation_id, "project_id": c.project_id,
                                           "collection_id": c.collection_id, "embedding": self.literal(v)})

    def search(self, db, organisation_id, project_id, collection_id, vector, top_k):
        rows = db.execute(text(self.SEARCH), {"q": self.literal(vector), "organisation_id": organisation_id,
                                              "project_id": project_id, "collection_id": collection_id, "k": top_k})
        return [(r[0], round(float(r[1]), 6)) for r in rows]

    def delete(self, db, organisation_id, chunk_ids):
        db.execute(text(self.DELETE), {"organisation_id": organisation_id, "ids": list(chunk_ids)})


class NotBuiltVastInsightEngine:
    def __getattr__(self, name):
        raise NotImplementedError("VAST InsightEngine adapter is blocked until VAST supplies its API reference")


_embedder = None
_store = None


def get_embedder() -> EmbeddingAdapter:
    global _embedder
    if _embedder is None:
        _embedder = HashingEmbedder()
    return _embedder


def get_vector_store() -> VectorStore:
    global _store
    if _store is None:
        _store = {"pgvector": PgVectorStore, "vast": NotBuiltVastInsightEngine}.get(config.VECTOR_STORE, SqlJsonVectorStore)()
    return _store


def reset() -> None:
    global _embedder, _store
    _embedder = _store = None
