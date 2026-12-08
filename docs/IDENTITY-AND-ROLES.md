# Identity, tenants and roles (programme F.3)

## Tenant id

The tenant id is the console's organisation id. An order (`POST /v1/internal/platform/orders`, test E1) creates the
organisation, then the Rafay organisation named by the tenant id, then the billing account whose tenant reference is
the same id. Every table carries it as `organisation_id`, and every query filters by it.

## Sign-in

| `AUTH_MODE` | How a request is signed in | Where |
|---|---|---|
| `mock` | `Authorization: Bearer dev:<email>` for a user already in the database | Local development only |
| `oidc` | `Authorization: Bearer <JWT>` issued by Keycloak, which federates the customer's identity provider | Staging and production |

With `oidc` the API checks the token's RS256 signature against the issuer's JWKS (found through
`OIDC_ISSUER/.well-known/openid-configuration`, cached for `OIDC_JWKS_TTL` seconds, refreshed on an unknown key id at
most every 30 seconds), its issuer (`OIDC_ISSUER`), audience (`OIDC_AUDIENCE`) and validity window (`exp`, `nbf`,
with `OIDC_LEEWAY` seconds of clock skew). Other algorithms, including `none` and HMAC, are refused. Tokens are not
stored.

## Claims to console user

| Claim (setting) | Default | Effect |
|---|---|---|
| `OIDC_EMAIL_CLAIM` | `email` | Identifies the user. `email_verified: false` is refused |
| `OIDC_TENANT_CLAIM` | `tenant_id` | The organisation id. A user is created in that tenant on first sign-in; an existing user of another tenant is refused (`tenant_mismatch`) |
| `OIDC_GROUPS_CLAIM` | `groups` | Group membership. Keycloak group paths (`/ML engineering`) match a console group by `external_id`, else by name. Groups with an `external_id` follow the token on every sign-in; groups made in the console are left alone |
| `OIDC_ADMIN_GROUP` | `org-admins` | Membership makes the user an organisation admin; leaving the group removes it at the next sign-in |

In Keycloak, add a hard-coded or user-attribute mapper for `tenant_id`, a group membership mapper for `groups`, and an
audience mapper for the console API's client id.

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

Sharon AI operations use operator routes (`/v1/internal/...`, `X-Operator-Key`): orders, tenant quotas, the tenant
sovereign flag, catalogue publishing, reconciliation runs and failure drills. In production the operator key is
replaced by an operator realm in Keycloak; that change is not built yet.
