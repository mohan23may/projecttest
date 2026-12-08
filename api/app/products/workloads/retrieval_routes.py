"""Data and retrieval services (A2.8): collections of customer documents, chunked and embedded, with similarity
search. Part of the `retrieval` service.

Documents are read with the same extractor as document datasets (`services/documents.py`). Search queries are
embedded in memory and never stored or audited.
"""
import base64
import binascii

from fastapi import APIRouter, Depends, Query
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ... import config, permissions as perm
from ...auth import current_user
from ...db import get_db
from ...routers.common import MAX_LIMIT, audit, page
from ...services import documents
from . import schemas
from .adapters.retrieval import EmbeddingAdapter, VectorStore, get_embedder, get_vector_store
from .common import iso, load
from .tables import Chunk, Collection, CollectionDocument

router = APIRouter(prefix="/v1/workloads/collections")
SERVICE = "retrieval"


def col_out(db: Session, c: Collection) -> dict:
    docs, chunks = db.execute(select(func.count(func.distinct(Chunk.document_id)), func.count(Chunk.id)).where(
        Chunk.organisation_id == c.organisation_id, Chunk.collection_id == c.id)).one()
    return {"id": c.id, "project_id": c.project_id, "name": c.name, "embedder": c.embedder, "dims": c.dims,
            "chunk_words": c.chunk_words, "documents": docs, "chunks": chunks, "created_at": iso(c.created_at),
            "created_by": c.created_by}


def doc_out(d: CollectionDocument) -> dict:
    return {"id": d.id, "collection_id": d.collection_id, "filename": d.filename, "size_bytes": d.size_bytes,
            "chunks": d.chunks, "created_at": iso(d.created_at), "created_by": d.created_by}


def split(text: str, words: int) -> list[str]:
    """Chunks of about `words` words with a small overlap (documents.chunks); a short text is one chunk."""
    text = documents.clean(text)
    pieces = documents.chunks(text, words=words, overlap=max(words // 6, 1))
    return pieces or ([text] if text else [])


@router.post("", status_code=201)
def create(project_id: str, body: schemas.CollectionIn, user=Depends(current_user), db: Session = Depends(get_db),
           embedder: EmbeddingAdapter = Depends(get_embedder)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    if db.scalar(select(Collection.id).where(Collection.organisation_id == project.organisation_id,
                                             Collection.project_id == project.id, Collection.name == body.name)):
        perm.deny("already_exists", "A collection with this name exists in the project", 409)
    c = Collection(organisation_id=project.organisation_id, project_id=project.id, name=body.name, embedder=embedder.name,
                   dims=embedder.dims, chunk_words=body.chunk_words, created_by=user.email)
    db.add(c)
    db.flush()
    audit(db, user, "collection.create", c.id, {"after": {"name": c.name, "embedder": c.embedder}})
    db.commit()
    return col_out(db, c)


@router.get("")
def list_collections(project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT), cursor: str | None = None,
                     user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    q = select(Collection).where(Collection.organisation_id == user.organisation_id, Collection.project_id == project.id)
    return page(db, q.order_by(Collection.name, Collection.id), limit, cursor, lambda c: col_out(db, c))


@router.get("/{collection_id}")
def get_collection(collection_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    return col_out(db, load(db, Collection, collection_id, project, "Collection"))


@router.delete("/{collection_id}", status_code=204)
def delete_collection(collection_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db),
                      store: VectorStore = Depends(get_vector_store)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    c = load(db, Collection, collection_id, project, "Collection")
    ids = list(db.scalars(select(Chunk.id).where(Chunk.organisation_id == c.organisation_id, Chunk.collection_id == c.id)))
    store.delete(db, c.organisation_id, ids)
    db.execute(delete(Chunk).where(Chunk.organisation_id == c.organisation_id, Chunk.collection_id == c.id))
    db.execute(delete(CollectionDocument).where(CollectionDocument.organisation_id == c.organisation_id,
                                                CollectionDocument.collection_id == c.id))
    db.delete(c)
    audit(db, user, "collection.delete", collection_id)
    db.commit()


@router.post("/{collection_id}/documents", status_code=201)
def ingest(collection_id: str, project_id: str, body: schemas.DocumentIn, user=Depends(current_user),
           db: Session = Depends(get_db), embedder: EmbeddingAdapter = Depends(get_embedder),
           store: VectorStore = Depends(get_vector_store)):
    """Extract text, chunk it, embed each chunk and store the vectors."""
    project = perm.require(db, user, project_id, "create", SERVICE)
    c = load(db, Collection, collection_id, project, "Collection")
    if c.embedder != embedder.name:
        perm.deny("embedder_changed", f"The collection was embedded with {c.embedder}; re-create it to use {embedder.name}", 409)
    try:
        raw = base64.b64decode(body.content_base64, validate=True)
    except (binascii.Error, ValueError):
        perm.deny("invalid_request", "content_base64 is not valid base64", 422)
    if len(raw) > config.MAX_UPLOAD_MB * 1024 * 1024:
        perm.deny("too_large", f"Documents are limited to {config.MAX_UPLOAD_MB} MB", 413)
    try:
        records, text = documents.extract(body.filename, raw)
    except ValueError as e:
        perm.deny("unsupported_format", str(e), 422)
    except Exception:
        perm.deny("unreadable_document", "The document could not be read", 422)
    # Chat or prompt/completion records in JSON files are training data, not reference text; only text is indexed.
    pieces = split(text, c.chunk_words)
    if not pieces:
        perm.deny("no_text", "No text found in the document", 422)
    d = CollectionDocument(organisation_id=c.organisation_id, project_id=c.project_id, collection_id=c.id,
                           filename=body.filename, size_bytes=len(raw), chunks=len(pieces), created_by=user.email)
    db.add(d)
    db.flush()
    rows = [Chunk(organisation_id=c.organisation_id, project_id=c.project_id, collection_id=c.id, document_id=d.id,
                  ordinal=i, text=p) for i, p in enumerate(pieces)]
    db.add_all(rows)
    db.flush()
    store.upsert(db, rows, embedder.embed(pieces))
    audit(db, user, "collection.ingest", d.id, {"collection_id": c.id, "filename": d.filename, "chunks": d.chunks})
    db.commit()
    return {**doc_out(d), "chunk_ids": [r.id for r in rows]}


@router.get("/{collection_id}/documents")
def list_documents(collection_id: str, project_id: str, limit: int = Query(default=50, ge=1, le=MAX_LIMIT),
                   cursor: str | None = None, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    c = load(db, Collection, collection_id, project, "Collection")
    q = select(CollectionDocument).where(CollectionDocument.organisation_id == user.organisation_id,
                                         CollectionDocument.project_id == project.id, CollectionDocument.collection_id == c.id)
    return page(db, q.order_by(CollectionDocument.created_at, CollectionDocument.id), limit, cursor, doc_out)


@router.delete("/{collection_id}/documents/{document_id}", status_code=204)
def delete_document(collection_id: str, document_id: str, project_id: str, user=Depends(current_user),
                    db: Session = Depends(get_db), store: VectorStore = Depends(get_vector_store)):
    project = perm.require(db, user, project_id, "create", SERVICE)
    c = load(db, Collection, collection_id, project, "Collection")
    d = load(db, CollectionDocument, document_id, project, "Document", collection_id=c.id)
    ids = list(db.scalars(select(Chunk.id).where(Chunk.organisation_id == d.organisation_id, Chunk.document_id == d.id)))
    store.delete(db, d.organisation_id, ids)
    db.execute(delete(Chunk).where(Chunk.organisation_id == d.organisation_id, Chunk.document_id == d.id))
    db.delete(d)
    audit(db, user, "collection.document_delete", document_id, {"collection_id": c.id})
    db.commit()


@router.post("/{collection_id}/search")
def search(collection_id: str, project_id: str, body: schemas.SearchIn, user=Depends(current_user),
           db: Session = Depends(get_db), embedder: EmbeddingAdapter = Depends(get_embedder),
           store: VectorStore = Depends(get_vector_store)):
    """Nearest chunks by cosine similarity: chunk ids, their documents and scores. The query is not stored."""
    project = perm.require(db, user, project_id, "use", SERVICE)
    c = load(db, Collection, collection_id, project, "Collection")
    hits = store.search(db, c.organisation_id, c.project_id, c.id, embedder.embed([body.query])[0], body.top_k)
    doc_of = dict(db.execute(select(Chunk.id, Chunk.document_id).where(
        Chunk.organisation_id == c.organisation_id, Chunk.collection_id == c.id, Chunk.id.in_([h[0] for h in hits]))).all()) if hits else {}
    return {"collection_id": c.id, "results": [{"chunk_id": cid, "document_id": doc_of.get(cid), "score": score}
                                               for cid, score in hits if cid in doc_of]}


@router.get("/{collection_id}/chunks/{chunk_id}")
def get_chunk(collection_id: str, chunk_id: str, project_id: str, user=Depends(current_user), db: Session = Depends(get_db)):
    project = perm.require(db, user, project_id, "read", SERVICE)
    c = load(db, Collection, collection_id, project, "Collection")
    ch = load(db, Chunk, chunk_id, project, "Chunk", collection_id=c.id)
    return {"id": ch.id, "collection_id": c.id, "document_id": ch.document_id, "ordinal": ch.ordinal, "text": ch.text}
