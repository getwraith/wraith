#!/bin/sh
# Build the effective torrc at container start so the control password never
# lives in the image or the repository.
set -eu

CONF=/tmp/torrc
cp /etc/tor/torrc "$CONF"

if [ -n "${TOR_CONTROL_PASSWORD:-}" ]; then
  HASH=$(tor --hash-password "${TOR_CONTROL_PASSWORD}" | tail -n 1)
  printf '\nHashedControlPassword %s\n' "$HASH" >> "$CONF"
elif [ "${TOR_COOKIE_AUTH:-false}" = "true" ]; then
  printf '\nCookieAuthentication 1\nCookieAuthFile /var/lib/tor/control.authcookie\nCookieAuthFileGroupReadable 1\n' >> "$CONF"
elif [ "${TOR_ALLOW_UNAUTHENTICATED_CONTROL:-false}" = "true" ]; then
  echo "WARNING: Tor control port has no authentication." >&2
  echo "         Set TOR_CONTROL_PASSWORD or keep the port on a private network." >&2
else
  echo "ERROR: TOR_CONTROL_PASSWORD is required." >&2
  echo "       Set it in .env, or explicitly allow an open control port with" >&2
  echo "       TOR_ALLOW_UNAUTHENTICATED_CONTROL=true on an isolated network." >&2
  exit 1
fi

# The image runs as `tor`, so ownership only needs fixing when started as root.
if [ "$(id -u)" = "0" ]; then
  chown tor:tor "$CONF"
fi
exec tor -f "$CONF"
