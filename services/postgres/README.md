# PostgreSQL support service

Small Alpine-based PostgreSQL 16 image with an init entrypoint that creates the
configured role/database on first volume start. Configured from root
`compose.yaml`; data persists in the `wraith-pgdata` volume.
