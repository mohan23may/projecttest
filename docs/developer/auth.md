# Authentication

Two kinds of credential, for two planes:

| Credential | Used for | Header | Where tools read it |
|---|---|---|---|
| Console token | Managing resources: projects, endpoints, keys, bare metal, clusters, Slurm | `Authorization: Bearer <token>` | `AICLOUD_TOKEN` (SDK `token=`, CLI `login --token-env`, provider `token`) |
| Project API key | The inference data plane: chat, responses, embeddings, files, batches | `Authorization: Bearer <key>` (or `x-api-key` for the Anthropic format) | `AICLOUD_API_KEY` (SDK `api_key=`, CLI `chat` and `batch`) |

**Console tokens** are OIDC access tokens issued by the platform's identity provider for a user or a service
account. What a token may do is decided by that identity's roles: organisation admin (creates projects), and per
project `project_admin`, `developer`, `inference_user` or `viewer`, limited to the services enabled in the project
(`docs/IDENTITY-AND-ROLES.md`). On a development API started with `AUTH_MODE=mock` the token `dev:<email>` signs in as
that seeded user; it is refused on any other API. In the browser console no token is used at all: oauth2-proxy keeps
the session in an HttpOnly cookie and forwards the token to the API (`docs/SECURITY.md`). Console API routes are
rate-limited per user and per organisation; a 429 answer carries `Retry-After`.

**API keys** belong to a project. Create them with `POST /v1/api-keys` (SDK `api_keys.create`, CLI `keys create`,
provider `aicloud_api_key`). The secret is returned **once**; the platform keeps only the name, the last four
characters and the gateway's id. Revoke a key at once if it leaks; revocation takes effect on the next request.

## Keeping secrets out of files

- The SDK reads `AICLOUD_TOKEN` and `AICLOUD_API_KEY` from the environment when you do not pass them.
- `aicloud login` saves the API URL and the **name** of the environment variable that holds the token
  (`~/.config/aicloud/config.json`, or `AICLOUD_CONFIG`). It writes a token to that file only if you pass `--token`
  yourself, and then makes the file readable by you only.
- The provider reads `AICLOUD_TOKEN`; prefer it to the `token` argument. `aicloud_api_key.secret` is in the state
  file (marked sensitive, so it is not printed): use an encrypted state backend (OpenTofu state encryption) or
  copy the secret into your secret manager and keep the state private.
- CI: give the pipeline a service account's token as a masked secret variable; do not echo it.

## Errors

A missing or invalid token gives 401 (`AuthenticationError` in the SDK). A token without the role or service gives
403 (`PermissionDenied`), with the code saying why (`role_not_allowed`, `service_not_enabled`, `service_not_in_plan`).
A project you have no role in answers 404, so its existence is not revealed.
