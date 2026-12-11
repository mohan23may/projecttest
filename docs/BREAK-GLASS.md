# Break-glass: emergency Keycloak admin access

> **This is a procedure, not code.** Nothing in this repository creates, enables or audits the break-glass account
> on its own. The steps below use Keycloak's own admin tools and the platform's secret store. Run them by hand, as
> written, and record each step.

## When to use it

Use break-glass only when you cannot reach the operator realm (`operators`) or the platform realm (`platform`)
through normal sign-in. Examples:

- the staff identity provider is down;
- an OpenTofu change locked every operator out;
- the realm's MFA flow is broken.

Do not use it for routine work. Do not use it to avoid a change review.

## What exists ahead of time

| Item | Where | Notes |
|---|---|---|
| Account `breakglass-admin` in the `master` realm | Keycloak | Admin role on `master` only. **Disabled** at rest. Password at least 32 random characters. OTP required. No email, so no reset by email |
| Password | Secret store, path `keycloak/breakglass/password` | Read policy needs **two** approvers from the platform security group (two-person rule) |
| OTP seed | Sealed envelope or hardware token, held by a second custodian | Never in the same store or with the same person as the password |
| Enable/disable rights | Kubernetes `exec` into the Keycloak pod (`kcadm.sh`), granted to the on-call SRE role through a time-bound RBAC binding | |
| Admin events | Keycloak realm `master`: admin events and login events on, with representation | Forwarded to the log store (Loki) with a retention of at least one year |

## Procedure

1. **Open an incident.** Record the incident id, the reason, and the names of the two people involved: an operator and an approver who is not the operator.
2. **Two-person approval.** The approver approves the secret-store read request. The custodian releases the OTP token. Neither person may do both.
3. **Time-bound enablement.**
   1. Grant the operator a RoleBinding for `exec` on the Keycloak pods with an expiry of **60 minutes**, for example through the access broker.
   2. The operator runs:

          kcadm.sh config credentials --server http://localhost:8080 --realm master --user <bootstrap-admin> ...
          kcadm.sh update users/<breakglass-id> -r master -s enabled=true

   3. Note the time in the incident.
4. **Do the fix.**
   - Sign in as `breakglass-admin` with password and OTP.
   - Change only what the incident needs.
   - Each change appears in the admin events.
5. **Close within the window.** Within 60 minutes of enablement:
   1. Disable the account: `kcadm.sh update users/<breakglass-id> -r master -s enabled=false`.
   2. Rotate its password in the secret store.
   3. Sign out its sessions: `kcadm.sh create users/<breakglass-id>/logout -r master`.
   4. Let the RoleBinding expire, or delete it.
6. **Review.** Within one working day:
   1. Export the admin events and login events for the window.
   2. Attach them to the incident.
   3. A second reviewer confirms that every change was needed and has been reconciled into OpenTofu (`infra/modules/keycloak`). Anything made by hand that is not in code is either added to code or reverted.

## Alerts

These alerts are configuration to add. They are not in this repository yet.

- Alert on any login event for `breakglass-admin`.
- Alert on any admin event that enables that account.
- Alert if the account is still enabled 60 minutes after it was enabled.

## What the console API does

Nothing special. The console API never accepts Keycloak's `master` realm:

- customer routes trust only `OIDC_ISSUER`;
- operator routes trust only `OPERATOR_OIDC_ISSUER` with the `platform-operator` role (docs/SECURITY.md).

Break-glass access to Keycloak therefore gives no direct access to tenant data through the API. Any operator access
granted during the incident is still written to `operator_audit_log`.
