"""Application security baseline: startup guard, security headers and CORS settings (docs/SECURITY.md).

- `startup_guard` refuses to start a misconfigured API: development sign-in (AUTH_MODE=mock) in staging or production,
  the shared operator key outside mock mode, OIDC without an issuer and audience, a wildcard CORS origin outside mock
  mode, create_all outside development, and no persistent signing key file (BAREMETAL_SIGNING_KEY_FILE) outside mock
  mode (an ephemeral key would invalidate every stored acceptance report and contract sign-off at restart).
- `SecurityHeaders` adds HSTS, X-Content-Type-Options, Referrer-Policy, X-Frame-Options, a CSP that denies
  everything (the API returns data, not pages; frame-ancestors 'none'), Permissions-Policy and Cache-Control: no-store
  on /v1 responses. The interactive API docs (/docs, /redoc) get the CSP they need to load.
"""
import os
from types import SimpleNamespace

PRODUCTION_LIKE = {"staging", "production", "prod"}

API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
# FastAPI's Swagger UI and ReDoc pages load their scripts and styles from jsDelivr and start them with an inline script.
DOCS_CSP = ("default-src 'none'; script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; "
            "style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; img-src 'self' data: https://fastapi.tiangolo.com; "
            "connect-src 'self'; worker-src blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
DOCS_PATHS = ("/docs", "/redoc")
PERMISSIONS_POLICY = ("accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), "
                      "payment=(), usb=(), interest-cohort=()")
HSTS = "max-age=63072000; includeSubDomains"

CORS_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
CORS_HEADERS = ["Authorization", "Content-Type", "X-API-Key", "X-Task", "X-Console-Request", "X-Operator-Key", "X-Operator-Name",
                "anthropic-version"]
CORS_EXPOSE = ["X-FOCUS-Version", "X-Data-As-Of", "Content-Disposition", "Retry-After"]


class StartupError(RuntimeError):
    pass


def startup_guard(cfg) -> None:
    """Raise StartupError when the settings must not run. `cfg` is app.config or any object with the same names."""
    env = (getattr(cfg, "ENVIRONMENT", "dev") or "dev").lower()
    mode = cfg.AUTH_MODE
    problems = []
    if mode not in ("mock", "oidc"):
        problems.append(f"AUTH_MODE={mode!r} is not one of mock, oidc")
    if mode == "mock" and env in PRODUCTION_LIKE:
        problems.append(f"AUTH_MODE=mock (development sign-in) is refused in ENVIRONMENT={env}")
    if mode != "mock":
        if getattr(cfg, "OPERATOR_KEY_SET", False):
            what = "the default operator key" if cfg.OPERATOR_KEY == cfg.DEFAULT_OPERATOR_KEY else "an operator key"
            problems.append(f"OPERATOR_KEY is set ({what}); outside AUTH_MODE=mock operators sign in to the Keycloak "
                            "operator realm (OPERATOR_OIDC_ISSUER) and the shared key is never accepted")
        if mode == "oidc" and (not cfg.OIDC_ISSUER or not cfg.OIDC_AUDIENCE):
            problems.append("AUTH_MODE=oidc needs OIDC_ISSUER and OIDC_AUDIENCE")
        if mode == "oidc" and not cfg.OPERATOR_OIDC_ISSUER:
            problems.append("AUTH_MODE=oidc needs OPERATOR_OIDC_ISSUER (the Keycloak operator realm)")
        if "*" in cfg.CORS_ORIGINS:
            problems.append("CORS_ORIGINS='*' is refused outside AUTH_MODE=mock; list the console origin(s)")
        if getattr(cfg, "DB_CREATE_ALL", False):
            problems.append("DB_CREATE_ALL=1 is for development only; run the Alembic migrations (api/migrations)")
        if mode == "oidc" and env in PRODUCTION_LIKE and getattr(cfg, "ORG_ADMIN_MIN_LOA", 0) <= 0:
            problems.append("ORG_ADMIN_MIN_LOA must be 1 or more in staging and production (step-up authentication "
                            "for contract accept, reservations and invoices)")
        key_file = getattr(cfg, "BAREMETAL_SIGNING_KEY_FILE", "")
        if not key_file:
            problems.append("BAREMETAL_SIGNING_KEY_FILE is required outside AUTH_MODE=mock (the Ed25519 key that signs "
                            "acceptance reports and contract sign-offs; without it a new key at every start would "
                            "invalidate stored signatures)")
        elif not os.path.isfile(key_file):
            problems.append(f"BAREMETAL_SIGNING_KEY_FILE={key_file!r} does not exist; provision the key file (it is "
                            "never generated outside AUTH_MODE=mock)")
    if problems:
        raise StartupError("refusing to start: " + "; ".join(problems))


def settings(**overrides):
    """A copy of app.config with some names replaced (for tests of the guard)."""
    from . import config
    names = {k: getattr(config, k) for k in dir(config) if k.isupper()}
    names.update(overrides)
    return SimpleNamespace(**names)


class SecurityHeaders:
    """Pure ASGI middleware (so streamed responses are not buffered) that adds the security headers."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path", "")
        csp = DOCS_CSP if path.startswith(DOCS_PATHS) else API_CSP

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                present = {k.lower() for k, _ in headers}

                def add(name: str, value: str):
                    if name.encode() not in present:
                        headers.append((name.encode(), value.encode()))
                add("strict-transport-security", HSTS)
                add("x-content-type-options", "nosniff")
                add("referrer-policy", "no-referrer")
                add("x-frame-options", "DENY")
                add("content-security-policy", csp)
                add("permissions-policy", PERMISSIONS_POLICY)
                add("cross-origin-opener-policy", "same-origin")
                if path.startswith("/v1/"):
                    add("cache-control", "no-store")
                message["headers"] = headers
            await send(message)

        return await self.app(scope, receive, send_with_headers)
