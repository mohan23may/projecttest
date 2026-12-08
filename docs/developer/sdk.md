# Python SDK

`sdk/python/aicloud`: a small typed client for API v1. Python 3.10+, one dependency (`httpx`).

    pip install ./sdk/python          # or put sdk/python on PYTHONPATH

```python
from aicloud import Client, Conflict

c = Client()                                      # AICLOUD_API_URL, AICLOUD_TOKEN, AICLOUD_API_KEY from the environment
cluster = next(x for x in c.projects.org_clusters() if x["name"] == "shared-serve")
project = c.projects.create("demo", services=["inference", "models", "bare_metal"], gpu_quota=16,
                            cluster_id=cluster["id"])
version = c.models.find(project["id"], "llama-3.1-8b-instruct")["latest_version"]
ep = c.endpoints.create(project["id"], "chat", gpu_type="H200")
ep = c.endpoints.deploy(project["id"], ep["id"], version["id"])
key = c.api_keys.create(project["id"], "my-app")           # key["secret"] is shown once

app = Client(api_key=key["secret"])
reply = app.chat.completions.create(ep["model"], [{"role": "user", "content": "Hello"}], max_tokens=64)
print(reply["choices"][0]["message"]["content"])
```

## What it covers

| Attribute | Methods | API |
|---|---|---|
| `projects` | `list`, `get`, `find(name_or_id)`, `create`, `set_services`, `org_clusters` | `/v1/projects`, `/v1/clusters` |
| `models` | `list(project_id, source=)`, `find(project_id, name)` | `/v1/models` |
| `endpoints` | `list`, `iter` (lazy pages), `get`, `create`, `deploy`, `promote`, `rollback`, `delete` | `/v1/endpoints` |
| `api_keys` | `list`, `create`, `revoke` | `/v1/api-keys` |
| `bare_metal` | `list`, `get`, `order`, `release` | `/v1/bare-metal` |
| `catalogue` | `get(product=, region=)`, `regions` | `/v1/platform/catalogue`, `/regions` |
| `clusters` | `list`, `get`, `create`, `scale`, `upgrade`, `delete` | `/v1/platform/clusters` |
| `instances` | `list`, `get`, `launch`, `release` | `/v1/platform/instances` |
| `slurm` | `list_clusters`, `create_cluster`, `delete_cluster`, `submit`, `list_jobs`, `get_job`, `cancel_job` | `/v1/workloads/slurm/...` |
| `serverless` | `signup(project_id)` (token), `models()` (key) | `/v1/inference/serverless/signup`, `/v1/inference/models` |
| `batches` (key) | `submit(requests)`, `upload`, `create`, `get`, `list`, `cancel`, `results` | `/v1/inference/files`, `/batches` |
| `chat.completions` (key) | `create(model, messages, stream=False, **params)` | `/v1/inference/chat/completions` |

Anything else: `c.request(method, path, params=, json_body=)` and `c.paginate(path, params)`.

Return values are the API's JSON, typed with `TypedDict`s in `aicloud.types` (`Project`, `Endpoint`, `ApiKey`, ...),
so editors and mypy know the fields and new fields from the API do not break you.

## Pagination

`list(...)` methods return every item: they follow `next_cursor` until it is null. `endpoints.iter(...)` and
`paginate(...)` yield lazily, one page request at a time. The cursor is opaque.

## Errors

Every error response becomes an exception with `.status`, `.code` and `.message`:

| Status | Exception |
|---|---|
| 400, 422 | `ValidationError` (FastAPI validation failures have code `validation_error`) |
| 401 | `AuthenticationError` |
| 403 | `PermissionDenied` |
| 404 | `NotFound` |
| 409 | `Conflict` (`already_exists`, `cluster_busy`, ...) |
| 429 | `RateLimited` |
| 5xx | `ServerError` |

All derive from `ApiError`, which derives from `AICloudError` (also raised for client-side problems such as a
data-plane call without an API key).

## Streaming and batches

```python
for chunk in app.chat.completions.create("demo/chat", messages, stream=True):
    print(chunk["choices"][0]["delta"].get("content", ""), end="")

b = app.batches.submit([{"model": "llama-3.1-8b-instruct", "messages": [{"role": "user", "content": q}]} for q in questions])
# later
if app.batches.get(b["id"])["status"] == "completed":
    for line in app.batches.results(b["id"]):
        print(line["custom_id"], line["response"]["body"]["choices"][0]["message"]["content"])
```

## Tests

`sdk/python/tests` run the real API in-process (FastAPI `TestClient` passed as `http_client=`) with mock adapters:

    PYTHONPATH=api:sdk/python api/.venv/bin/python -m pytest sdk/python/tests
