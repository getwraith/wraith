#!/bin/sh
set -eu
: "${POSTGRES_DB:=wraith}"
: "${POSTGRES_USER:=wraith}"
: "${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}"
if [ ! -f "$PGDATA/PG_VERSION" ]; then
  initdb --auth=trust --username=postgres >/dev/null
  echo "host all all all trust" >> "$PGDATA/pg_hba.conf"
  pg_ctl -D "$PGDATA" -o "-c listen_addresses=''" -w start >/dev/null
  psql -v ON_ERROR_STOP=1 -U postgres -c "CREATE ROLE \"$POSTGRES_USER\" LOGIN PASSWORD '$POSTGRES_PASSWORD';" >/dev/null
  createdb -U postgres -O "$POSTGRES_USER" "$POSTGRES_DB"
  pg_ctl -D "$PGDATA" -m fast -w stop >/dev/null
fi
exec postgres -c listen_addresses=0.0.0.0 -c max_connections=100
