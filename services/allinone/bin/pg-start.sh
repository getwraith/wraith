#!/bin/sh
set -eu
PG_BIN="$(dirname "$(find /usr/lib/postgresql -name initdb -type f | head -n1)")"
DATA="$WRAITH_DATA_DIR/pg"
if [ ! -f "$DATA/PG_VERSION" ]; then
  "$PG_BIN/initdb" -D "$DATA" --auth=trust --username=postgres >/dev/null
  printf 'host all all 127.0.0.1/32 trust\n' >> "$DATA/pg_hba.conf"
  "$PG_BIN/pg_ctl" -D "$DATA" -o "-c listen_addresses=127.0.0.1 -c unix_socket_directories=/tmp" -w start >/dev/null
  "$PG_BIN/psql" -h 127.0.0.1 -U postgres -v ON_ERROR_STOP=1 \
    -c "CREATE ROLE \"$POSTGRES_USER\" LOGIN PASSWORD '$POSTGRES_PASSWORD';" >/dev/null
  "$PG_BIN/createdb" -h 127.0.0.1 -U postgres -O "$POSTGRES_USER" "$POSTGRES_DB"
  "$PG_BIN/pg_ctl" -D "$DATA" -m fast -w stop >/dev/null
fi
exec "$PG_BIN/postgres" -D "$DATA" -c listen_addresses=127.0.0.1 -c unix_socket_directories=/tmp -c max_connections=100
