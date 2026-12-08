# Public API: reference and versioning

`openapi.json` in this folder is the OpenAPI 3.1 document of the public API, exported from the FastAPI app
(programme work package C.10). Regenerate it after any route change:

    cd api && python scripts/export_openapi.py           # writes docs/api/openapi.json
    cd api && python scripts/export_openapi.py --check   # fails if the committed file is out of date

The export runs the app with `AUTH_MODE=mock` and a throwaway SQLite database; it starts nothing and calls no adapter.
It leaves out the development-only routes (`/v1/dev/...`), adds a tag to every operation from its path (projects,
endpoints, api-keys, bare-metal, clusters, slurm, operator, ...) and refuses duplicate operation ids. The SDK test
`sdk/python/tests/test_openapi.py` checks that the committed file is current and that every path the SDK calls is in it.

Clients built on it: the Python SDK (`sdk/python`), the `aicloud` CLI (`cli/`) and the OpenTofu/Terraform provider
(`terraform-provider/`). The developer portal is `docs/developer/`.

## Conventions

- Base URL: `https://<api host>`; every route starts with `/v1`. Project-scoped routes take `?project_id=`.
- Authentication: `Authorization: Bearer <token>`. Console routes take an OIDC access token (`dev:<email>` only on an
  API started with `AUTH_MODE=mock`). The inference data plane under `/v1/inference` (`chat/completions`, `responses`,
  `embeddings`, `files`, `batches`, ...) takes a project API key instead, OpenAI-compatible; the Anthropic-format route
  takes it in `x-api-key`. Operator routes (`/v1/internal/...`, tag `operator`) take `X-Operator-Key` and are not for
  customers.
- Errors: `{"error": {"code": "<machine code>", "message": "<text>"}}` with the HTTP status. Data-plane errors add
  `type` (the OpenAI shape). A body that fails validation returns 422 with FastAPI's `{"detail": [...]}`; the SDK maps
  both to the same exceptions.
- Pagination: list routes that can grow take `limit` (1 to the route maximum) and `cursor`, and return
  `{"items": [...], "next_cursor": "<opaque>" | null}`. Pass `next_cursor` back unchanged; do not build or parse it
  (it is an offset today and may become a keyset cursor without notice). Short lists return `{"items": [...]}` or a
  plain array without a cursor.
- Secrets are returned once: an API key's `secret` appears only in the response to `POST /v1/api-keys`.

## Versioning and deprecation policy

- **Version in the path.** `/v1` is the only version. A new major version gets a new prefix (`/v2`) and both are
  served side by side during the deprecation window.
- **Compatible changes stay in `/v1`** without notice: new routes, new optional request fields, new response fields,
  new enum values in responses, new error codes for new failure cases. Clients must ignore unknown response fields
  and treat unknown enum values as "other". The SDK and the provider do.
- **Breaking changes need a new major version:** removing or renaming a route or field, changing a field's type or
  meaning, making an optional request field required, changing an error code for an existing case, or changing
  pagination or authentication.
- **Deprecation.** A route or field to be removed is marked `deprecated: true` in `openapi.json`, listed in the
  changelog, and answered with `Deprecation: true` and `Sunset: <date>` headers (RFC 8594) for at least **12 months**
  before removal from `/v1`'s successor; `/v1` as a whole is supported for at least 12 months after `/v2` is generally
  available. Customers with API keys or tokens that used a deprecated route in the last 30 days are told directly.
- **Clients.** The SDK, CLI and provider are versioned with semantic versioning and state the API version they target
  (`aicloud.API_VERSION`, the provider's `client.APIVersion`). A client minor release never needs a newer API minor
  behaviour than the one it was tested against.

Not built yet: the `Deprecation`/`Sunset` headers (nothing is deprecated), a published changelog page, and a hosted
copy of this document. Those belong to the release process when the first deprecation happens.
