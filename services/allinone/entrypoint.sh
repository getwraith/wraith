#!/bin/sh
set -eu

export WRAITH_DATA_DIR="${WRAITH_DATA_DIR:-/data}"
export WRAITH_HTTP_PORT="${WRAITH_HTTP_PORT:-8080}"
SECRETS="$WRAITH_DATA_DIR/config/secrets.env"

mkdir -p "$WRAITH_DATA_DIR/config" "$WRAITH_DATA_DIR/pg" "$WRAITH_DATA_DIR/tor" /var/run/postgresql /var/log/wraith /tmp/wraith

gen_hex() { python3 -c 'import secrets; print(secrets.token_hex(32))'; }
gen_token() { python3 -c 'import secrets; print(secrets.token_urlsafe(32))'; }

if [ ! -f "$SECRETS" ]; then
  POSTGRES_USER_VALUE="${POSTGRES_USER:-wraith}"
  POSTGRES_DB_VALUE="${POSTGRES_DB:-wraith}"
  POSTGRES_PASSWORD_VALUE="${POSTGRES_PASSWORD:-$(gen_hex)}"
  INTERNAL_TOKEN_VALUE="${WRAITH_INTERNAL_TOKEN:-$(gen_token)}"
  SESSION_SECRET_VALUE="${SESSION_SECRET:-$(gen_token)}"
  TOR_PASSWORD_VALUE="${TOR_CONTROL_PASSWORD:-$(gen_hex)}"
  umask 077
  cat > "$SECRETS" <<SECRETS_EOF
POSTGRES_USER=$POSTGRES_USER_VALUE
POSTGRES_DB=$POSTGRES_DB_VALUE
POSTGRES_PASSWORD=$POSTGRES_PASSWORD_VALUE
WRAITH_INTERNAL_TOKEN=$INTERNAL_TOKEN_VALUE
SESSION_SECRET=$SESSION_SECRET_VALUE
TOR_CONTROL_PASSWORD=$TOR_PASSWORD_VALUE
SECRETS_EOF
  chmod 600 "$SECRETS"
fi

set -a
# shellcheck disable=SC1090
. "$SECRETS"
set +a

: "${ADMIN_USERNAME:=admin}"
: "${WRAITH_PUBLIC_URL:=http://localhost:${WRAITH_HTTP_PORT}}"
: "${WRAITH_MCP_PUBLIC_URL:=${WRAITH_PUBLIC_URL%/}/mcp}"
: "${WRAITH_DOCS_PUBLIC_URL:=https://getwraith.github.io/wraith-website}"
: "${TOR_SOCKS:=socks5h://127.0.0.1:9050}"
: "${TOR_CONTROL:=127.0.0.1:9051}"
: "${EGRESS_MODE:=tor}"
export ADMIN_USERNAME WRAITH_PUBLIC_URL WRAITH_MCP_PUBLIC_URL WRAITH_DOCS_PUBLIC_URL
export TOR_SOCKS TOR_CONTROL EGRESS_MODE
unset ADMIN_PASSWORD ADMIN_PASSWORD_HASH || true

chown postgres:postgres "$WRAITH_DATA_DIR/pg" /var/run/postgresql
chown debian-tor:debian-tor "$WRAITH_DATA_DIR/tor" /var/log/wraith
chmod 700 "$WRAITH_DATA_DIR/tor"

exec /usr/bin/supervisord -c /app/allinone/supervisord.conf
