"""BatchAdapter (A1.9): the batch system that runs JSONL files of requests on spare capacity within a completion
window. In production this is the Rafay Token Factory batch queue (or a Kueue job over vLLM); `BATCH_ADAPTER=rafay`
is blocked on Rafay's API reference.

The mock reads the input file from object storage, waits `MOCK_BATCH_START_SECONDS` for spare capacity, then sends
each line through the gateway with the `batch` class: the gateway admits batch only below its spare-capacity
threshold and meters the tokens under the batch SKU (`batch.<model>.*`), which the billing platform prices at the
batch rate. Lines refused for capacity wait for a later pass; a job not finished when its window ends expires with
the results it has. Output and error files are written back to the customer's storage in the OpenAI batch shape.
"""
import json
from dataclasses import dataclass, field
from typing import Protocol

from ... import config
from ...adapters.gateway import GatewayError, get_gateway
from ...adapters.storage import get_storage
from . import formats

WINDOWS = {"24h": 86400}
ENDPOINTS = ("/v1/chat/completions", "/v1/responses", "/v1/embeddings")


@dataclass(frozen=True)
class BatchSpec:
    job_id: str
    organisation_id: str
    project_id: str
    key_external_id: str        # the gateway's id of the submitting key, never the secret
    endpoint: str
    input_uri: str
    output_uri: str
    error_uri: str
    window_seconds: int
    serverless_allowed: bool


@dataclass
class BatchStatus:
    state: str                  # validating | in_progress | completed | expired | cancelled
    total: int = 0
    completed: int = 0
    failed: int = 0
    in_progress_at: float | None = None
    finished_at: float | None = None
    output_written: bool = False
    error_written: bool = False
    output_uri: str | None = None
    error_uri: str | None = None
    detail: dict = field(default_factory=dict)


class BatchAdapter(Protocol):
    def submit(self, spec: BatchSpec) -> str: ...
    def status(self, external_id: str) -> BatchStatus: ...
    def cancel(self, external_id: str) -> None: ...


def validate_lines(data: bytes) -> list[dict]:
    """Checks an uploaded batch file: JSONL, one request per line with custom_id, method POST, a supported url and a
    body with a model. Raises GatewayError naming the first bad line."""
    out, ids = [], set()
    for n, raw in enumerate(data.decode("utf-8", errors="replace").splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            line = json.loads(raw)
        except ValueError as e:
            raise GatewayError(400, "invalid_batch_file", f"Line {n} is not JSON") from e
        if not isinstance(line, dict) or not line.get("custom_id") or line.get("method") != "POST" \
                or line.get("url") not in ENDPOINTS or not isinstance(line.get("body"), dict) or not line["body"].get("model"):
            raise GatewayError(400, "invalid_batch_file",
                               f"Line {n} needs custom_id, method POST, url in {list(ENDPOINTS)} and a body with a model")
        if line["custom_id"] in ids:
            raise GatewayError(400, "invalid_batch_file", f"Line {n} repeats custom_id {line['custom_id']!r}")
        ids.add(line["custom_id"])
        out.append(line)
    if not out:
        raise GatewayError(400, "invalid_batch_file", "The file has no requests")
    return out


def run_line(line: dict, key: dict, job_id: str, serverless_allowed: bool) -> dict:
    """One request through the gateway as the batch class; returns the OpenAI response body."""
    gateway = get_gateway()
    body, url = line["body"], line["url"]
    if url == "/v1/embeddings":
        req = formats.from_embeddings(body)
        req.batch_id = job_id
        return formats.embeddings_response(gateway.infer_for_key(key, req, serverless_allowed), body)
    req = formats.from_chat(body, None) if url == "/v1/chat/completions" else formats.from_responses(body, None)
    req.batch_id, req.service_tier = job_id, "standard"
    r = gateway.infer_for_key(key, req, serverless_allowed)
    f = formats.finish(r, req)
    return formats.chat_response(r, f) if url == "/v1/chat/completions" else formats.responses_response(r, f, body)


class MockBatchSystem:
    def __init__(self, clock=None, start_after: float | None = None) -> None:
        self.clock = clock or (lambda: get_gateway().clock())
        self.start_after = config.MOCK_BATCH_START_SECONDS if start_after is None else start_after
        self.jobs: dict[str, dict] = {}

    def submit(self, spec: BatchSpec) -> str:
        external_id = f"bq-{spec.job_id}"
        lines = validate_lines(get_storage().read_bytes(spec.input_uri) or b"")
        self.jobs[external_id] = {"spec": spec, "created": self.clock(), "status": BatchStatus("in_progress", total=len(lines),
                                  in_progress_at=self.clock(), output_uri=spec.output_uri, error_uri=spec.error_uri), "next": 0, "out": [], "err": []}
        return external_id

    def cancel(self, external_id: str) -> None:
        job = self.jobs.get(external_id)
        if job and job["status"].state in ("validating", "in_progress"):
            self._close(job, "cancelled")

    def _close(self, job: dict, state: str) -> None:
        st, spec, storage = job["status"], job["spec"], get_storage()
        if job["out"]:
            storage.put(spec.output_uri, ("\n".join(json.dumps(l) for l in job["out"]) + "\n").encode())
            st.output_written = True
        if job["err"]:
            storage.put(spec.error_uri, ("\n".join(json.dumps(l) for l in job["err"]) + "\n").encode())
            st.error_written = True
        job["out"], job["err"] = [], []                    # results now live only in the customer's storage
        st.state, st.finished_at = state, self.clock()

    def status(self, external_id: str) -> BatchStatus:
        job = self.jobs.get(external_id)
        if job is None:
            return BatchStatus("failed", detail={"reason": "not found"})
        st, spec = job["status"], job["spec"]
        if st.state != "in_progress":
            return st
        now = self.clock()
        if now >= job["created"] + self.start_after:
            self._run(job)
        if st.state == "in_progress" and now >= job["created"] + spec.window_seconds:
            self._close(job, "expired")
        return st

    def _run(self, job: dict) -> None:
        spec, st = job["spec"], job["status"]
        gateway = get_gateway()
        try:
            key = gateway.key_info(spec.key_external_id)
        except GatewayError:
            key = None
        lines = validate_lines(get_storage().read_bytes(spec.input_uri) or b"")
        while job["next"] < len(lines):
            line = lines[job["next"]]
            rid = f"batch_req_{spec.job_id[-8:]}_{job['next']:06d}"
            if key is None:
                job["err"].append({"id": rid, "custom_id": line["custom_id"], "response": None,
                                   "error": {"code": "invalid_api_key", "message": "The submitting key was revoked"}})
                st.failed += 1
                job["next"] += 1
                continue
            try:
                body = run_line(line, key, spec.job_id, spec.serverless_allowed)
            except GatewayError as e:
                if e.code == "capacity_exceeded":
                    return                                  # no spare capacity now: try again on a later pass
                err, _ = formats.openai_error(e)
                job["err"].append({"id": rid, "custom_id": line["custom_id"],
                                   "response": {"status_code": e.status, "request_id": rid, "body": err}, "error": None})
                st.failed += 1
            else:
                job["out"].append({"id": rid, "custom_id": line["custom_id"],
                                   "response": {"status_code": 200, "request_id": rid, "body": body}, "error": None})
                st.completed += 1
            job["next"] += 1
        self._close(job, "completed")


class NotBuiltBatch:
    def __getattr__(self, name):
        raise NotImplementedError("Rafay Token Factory batch adapter is blocked until Rafay supplies its API reference (SPEC.md 17.7)")


_instance = None


def get_batch() -> BatchAdapter:
    global _instance
    if _instance is None:
        _instance = MockBatchSystem() if config.BATCH_ADAPTER == "mock" else NotBuiltBatch()
    return _instance


def reset() -> None:
    global _instance
    _instance = None
