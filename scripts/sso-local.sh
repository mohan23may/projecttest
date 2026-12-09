#!/usr/bin/env bash
# Single sign-on on this computer (docs/RUN-LOCALLY.md, "Single sign-on"): Keycloak in dev mode, oauth2-proxy, the API
# with AUTH_MODE=oidc and the console built with NEXT_PUBLIC_AUTH_MODE=oidc, through docker compose (profile "sso").
#
#   bash scripts/sso-local.sh          # then open http://localhost:4180
#   bash scripts/sso-local.sh down     # stop and remove the containers (the database volume stays)
#
# The first run writes random secrets and passwords to .env.sso (git-ignored, readable only by you). Local only: the
# realms in deploy/local/keycloak are a simplified copy of infra/modules/keycloak (see docs/RUN-LOCALLY.md).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
ENV_FILE="$ROOT/.env.sso"
command -v docker >/dev/null || { echo "docker is not installed"; exit 1; }

if [ "${1:-up}" = down ]; then
  exec docker compose --profile sso --env-file "$ENV_FILE" down
fi

rand() { python3 -c "import secrets,sys; print(secrets.token_urlsafe(int(sys.argv[1])))" "$1"; }
if [ ! -f "$ENV_FILE" ]; then
  umask 077
  {
    echo "KEYCLOAK_ADMIN_PASSWORD=$(rand 18)"
    echo "CONSOLE_CLIENT_SECRET=$(rand 32)"
    echo "OAUTH2_PROXY_COOKIE_SECRET=$(python3 -c 'import secrets; print(secrets.token_hex(16))')"   # 32 bytes: AES-256
    echo "LOCAL_USER_PASSWORD=$(rand 12)"
    echo "LOCAL_OPERATOR_PASSWORD=$(rand 16)"
  } > "$ENV_FILE"
  echo "== Wrote $ENV_FILE (secrets for this computer only)"
fi

echo "== Users (password: LOCAL_USER_PASSWORD in .env.sso)"
echo "   alice@harbourbank.test  organisation admin, Harbour Bank (sets up OTP at first sign-in)"
echo "   dev@harbourbank.test    developer, ML engineering group"
echo "   admin@other.test        organisation admin, Other Co"
echo "== Console: http://localhost:4180    Keycloak admin: http://localhost:8080 (admin / KEYCLOAK_ADMIN_PASSWORD)"
exec docker compose --profile sso --env-file "$ENV_FILE" up --build keycloak api-sso web-sso oauth2-proxy
