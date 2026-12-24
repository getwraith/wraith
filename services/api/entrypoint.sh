#!/bin/sh
set -eu
alembic -c /app/services/api/alembic.ini upgrade head
exec uvicorn wraith_api.main:create_app --factory --host 0.0.0.0 --port 8000
