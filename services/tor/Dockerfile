FROM alpine:3.20

RUN apk add --no-cache tor tini

COPY torrc /etc/tor/torrc
COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh \
    && mkdir -p /var/lib/tor \
    && chown -R tor:tor /var/lib/tor \
    && chmod 700 /var/lib/tor

EXPOSE 9050 9051

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD nc -z 127.0.0.1 9050 || exit 1

# Tor's DataDirectory must belong to the user Tor runs as, so drop privileges.
USER tor

ENTRYPOINT ["/sbin/tini", "--", "/entrypoint.sh"]
