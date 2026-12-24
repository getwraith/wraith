#!/bin/sh
set -eu
export HOME="$WRAITH_DATA_DIR/tor"
CONF="$WRAITH_DATA_DIR/tor/torrc"
cp /etc/wraith-torrc "$CONF"
HASH="$(tor --hash-password "$TOR_CONTROL_PASSWORD" 2>/dev/null | grep -E '^16:[0-9A-F]+$' | tail -n1)"
if [ -z "$HASH" ]; then
  echo "Could not create Tor control password hash" >&2
  exit 1
fi
printf '\nHashedControlPassword %s\nDataDirectory %s/tor\n' "$HASH" "$WRAITH_DATA_DIR" >> "$CONF"
exec tor -f "$CONF"
