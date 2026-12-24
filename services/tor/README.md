# Tor support service

Minimal Tor sidecar with SOCKS (`9050`) and Control (`9051`) ports, short
circuit lifetimes and opt-in control auth (`TOR_CONTROL_PASSWORD`, cookie auth,
or explicit unauthenticated opt-in for isolated networks). Used by
`packages/core/anonymity` for default anonymous egress.
