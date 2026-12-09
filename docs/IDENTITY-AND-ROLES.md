# Identity, tenants and roles (programme F.3)

## Tenant id

The tenant id is the console's organisation id. An order (`POST /v1/internal/platform/orders`, test E1) creates the
organisation, then the Rafay organisation named by the tenant id, then the billing account whose tenant reference is
the same id. Every table carries it as `organisation_id`, and every query filters by it.

## Sign-in

| `AUTH_MODE` | How a request is signed in | Where |
|---|---|---|
| `mock` | `Authorization: Bearer dev:<email>` for a user already in the database | Local development only |
| `oidc` | `Authorization: Bearer <JWT>` issued by Keycloak, which federates the customer's identity provider; or, for the browser console, the same token forwarded by oauth2-proxy in `X-Forwarded-Access-Token` (the browser holds only an HttpOnly session cookie; `docs/SECURITY.md`) | Staging and production |

With `oidc` the API checks the token's RS256 signature against the issuer's JWKS (found through
`OIDC_ISSUER/.well-known/openid-configuration`, cached for `OIDC_JWKS_TTL` seconds, refreshed on an unknown key id at
most every 30 seconds), its issuer (`OIDC_ISSUER`), audience (`OIDC_AUDIENCE`) and validity window (`exp`, `nbf`,
with `OIDC_LEEWAY` seconds of clock skew) and a lifetime (`exp - iat`) of at most `OIDC_MAX_TOKEN_LIFETIME`. Other
algorithms, including `none` and HMAC, are refused. Tokens are not stored. `GET /v1/me` returns the signed-in user;
`POST /v1/auth/sign-out` records the sign-out. The console's sign-in runs through oauth2-proxy
(`deploy/components/oauth2-proxy`) and is built with `NEXT_PUBLIC_AUTH_MODE=oidc`; the development sign-in page exists
only in a console built in mock mode.

## Claims to console user

| Claim (setting) | Default | Effect |
|---|---|---|
| `OIDC_EMAIL_CLAIM` | `email` | Identifies the user. `email_verified: false` is refused |
| `OIDC_TENANT_CLAIM` | `tenant_id` | The organisation id. A user is created in that tenant on first sign-in; an existing user of another tenant is refused (`tenant_mismatch`) |
| `OIDC_GROUPS_CLAIM` | `groups` | Group membership. Keycloak group paths (`/ML engineering`) match a console group by `external_id`, else by name. Groups with an `external_id` follow the token on every sign-in; groups made in the console are left alone |
| `OIDC_ADMIN_GROUP` | `org-admins` | Membership makes the user an organisation admin; leaving the group removes it at the next sign-in |

The Keycloak realms are code (`infra/modules/keycloak`): the `console` client carries a user-attribute mapper
`organisation_id` -> `tenant_id`, a group membership mapper for `groups` and an audience mapper for `console-api`. Each
customer's identity provider (OIDC or SAML, `customer_identity_providers`) sets the tenant id on its users and maps the
customer's admin group to `org-admins`. Organisation admins must sign in with OTP or WebAuthn.

## Role model

Roles are given to groups (or users) on a project through role bindings (SPEC.md 15.3, 15.4). A binding can be
narrowed to some of the project's services.

| Role | Actions | Platform resources (`/v1/platform`) |
|---|---|---|
| Organisation admin | All, in every project of the tenant | Also tenant-level: reservations, capacity, marketplace purchases, sovereignty flags and evidence, billing views |
| Project admin | read, use, create, manage | Clusters, instances, enclaves in the project |
| Developer | read, use, create | Create, scale, upgrade, roll back, fail over and delete clusters; launch and release instances; enclaves |
| Inference user | read, use | Read only for platform resources |
| Viewer | read | Read only |

Sharon AI operations use operator routes (`/v1/internal/...`): orders, tenant quotas, the tenant sovereign flag,
catalogue publishing, reconciliation runs and failure drills. With `AUTH_MODE=oidc` they take only an access token from
the Keycloak operator realm (`OPERATOR_OIDC_ISSUER`, audience `operator-api`, realm role `platform-operator`; MFA for
every operator). The shared `X-Operator-Key` exists only with `AUTH_MODE=mock`, and the API refuses to start outside
mock mode when `OPERATOR_KEY` is set. Operator actions are written to `operator_audit_log` (`docs/SECURITY.md`).
