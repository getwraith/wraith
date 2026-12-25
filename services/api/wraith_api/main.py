"""Wraith API v1 application factory."""
from __future__ import annotations

import os
import re
from typing import Optional

from fastapi import FastAPI

from wraith_core.auth import AdminConfig, ensure_bootstrap_admin, load_admin_config, serializer_for
from wraith_core.db import Base, create_engine_for, create_session_factory
from wraith_api.routers.auth import register_auth_routes
from wraith_api.routers.data import register_data_routes
from wraith_api.routers.delivery import register_delivery_routes
from wraith_api.routers.internal import register_internal_routes
from wraith_api.routers.jobs import register_job_routes
from wraith_api.routers.oauth import register_oauth_routes
from wraith_api.routers.pages import register_page_routes
from wraith_api.routers.proxies import register_proxy_routes
from wraith_api.routers.resources import register_resource_action_routes
from wraith_api.routers.scim import register_scim_routes
from wraith_api.routers.setup import register_setup_routes
from wraith_api.routers.users import register_user_routes
from wraith_api.routers.sources import register_source_routes
from wraith_api.routers.workspaces import register_workspace_routes

INTERNAL_TOKEN_ENV = "WRAITH_INTERNAL_TOKEN"


def create_app(
    database_url: Optional[str] = None,
    *,
    admin: Optional[AdminConfig] = None,
    create_tables: bool = False,
) -> FastAPI:
    admin = admin or load_admin_config()
    engine = create_engine_for(database_url)
    if create_tables:
        Base.metadata.create_all(engine)
    factory = create_session_factory(engine)
    try:
        ensure_bootstrap_admin(factory, admin)
    except Exception:
        pass
    app = FastAPI(title="Wraith API", version="0.0.1", docs_url=None, redoc_url=None)
    app.state.engine = engine
    app.state.session_factory = factory
    app.state.admin = admin
    app.state.serializer = serializer_for(admin)
    app.state.internal_token = os.getenv(INTERNAL_TOKEN_ENV, "")

    @app.get("/api/v1/health")
    def health():
        return {"ok": True, "service": "wraith-api"}

    register_auth_routes(app)
    register_source_routes(app)
    register_page_routes(app)
    register_job_routes(app)
    register_data_routes(app)
    register_delivery_routes(app)
    register_internal_routes(app, factory)
    register_user_routes(app)
    register_setup_routes(app)
    register_proxy_routes(app)
    register_oauth_routes(app)
    register_workspace_routes(app)
    register_resource_action_routes(app)
    register_scim_routes(app)

    @app.middleware("http")
    async def workspace_path_prefix(request, call_next):
        """Allow /api/v1/workspaces/<id|slug>/<resource> as a workspace selector."""
        match = re.match(r"^/api/v1/workspaces/([^/]+)/(.+)$", request.url.path)
        if match:
            key, rest = match.group(1), match.group(2)
            first = rest.split("/", 1)[0]
            if first not in {"members", "invites", "restore"} and not key.isdigit():
                # Slug-style resource prefix (numeric ids are handled below too).
                pass
            if first not in {"members", "invites", "restore"}:
                request.scope["path"] = "/api/v1/" + rest
                request.scope["raw_path"] = request.scope["path"].encode("utf-8")
                request.state.workspace_key = key
        return await call_next(request)

    return app
