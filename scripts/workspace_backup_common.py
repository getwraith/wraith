#!/usr/bin/env python3
"""Shared helpers for workspace-scoped logical backup and restore scripts."""
from __future__ import annotations

import datetime
import json
import os
from typing import Any, Dict, Iterable, List

from sqlalchemy import MetaData, Table, create_engine, delete, select

FORMAT = "wraith-workspace-backup-v1"

# Parents before children; restore deletes in reverse order.
TABLE_ORDER = [
    "channels",
    "sources",
    "jobs",
    "source_revisions",
    "sample_snapshots",
    "job_revisions",
    "job_sources",
    "job_channels",
    "runs",
    "run_sources",
    "items",
    "deliveries",
    "delivery_batches",
    "outbox_events",
    "audit_events",
    "user_invites",
    "oauth_clients",
    "oauth_codes",
    "api_tokens",
]

# api_tokens.workspace_id is nullable because NULL means all workspaces; a
# workspace backup only includes tokens explicitly scoped to that workspace.
WORKSPACE_SCOPED_TABLES = [name for name in TABLE_ORDER]


def database_url(explicit: str | None = None) -> str:
    return (
        explicit
        or os.getenv("WRAITH_DATABASE_URL")
        or os.getenv("DATABASE_URL")
        or "postgresql+psycopg://wraith:wraith@localhost:5432/wraith"
    )


def engine_for(url: str):
    return create_engine(url, future=True)


def reflected_tables(engine) -> Dict[str, Table]:
    metadata = MetaData()
    metadata.reflect(bind=engine)
    return {name: metadata.tables[name] for name in TABLE_ORDER if name in metadata.tables}


def encode_value(value: Any) -> Any:
    if isinstance(value, (datetime.datetime, datetime.date)):
        return {"__wraith_datetime__": value.isoformat()}
    if isinstance(value, (dict, list)):
        # Preserve nested JSON as-is; only datetime wrappers are reserved keys.
        return value
    return value


def decode_value(value: Any) -> Any:
    if isinstance(value, dict) and set(value.keys()) == {"__wraith_datetime__"}:
        raw = str(value["__wraith_datetime__"])
        try:
            return datetime.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return datetime.date.fromisoformat(raw)
    return value


def serialize_row(row: Dict[str, Any]) -> Dict[str, Any]:
    return {key: encode_value(value) for key, value in row.items()}


def deserialize_row(row: Dict[str, Any]) -> Dict[str, Any]:
    return {key: decode_value(value) for key, value in row.items()}


def load_backup(path: str) -> Dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if data.get("format") != FORMAT:
        raise SystemExit(f"Unsupported backup format: {data.get('format')!r}")
    return data


def resolve_workspace(connection, *, workspace_id: int | None = None, slug: str | None = None):
    workspace = Table("workspace", MetaData(), autoload_with=connection)
    if workspace_id is not None:
        row = connection.execute(select(workspace).where(workspace.c.id == workspace_id)).mappings().first()
    elif slug:
        row = connection.execute(select(workspace).where(workspace.c.slug == slug)).mappings().first()
    else:
        raise SystemExit("Specify --workspace-id or --workspace-slug.")
    if row is None:
        raise SystemExit("Workspace not found.")
    return dict(row)


def read_workspace_rows(connection, table: Table, workspace_id: int) -> List[Dict[str, Any]]:
    rows = connection.execute(
        select(table).where(table.c.workspace_id == workspace_id).order_by(*[column for column in table.primary_key.columns])
    ).mappings().all()
    return [serialize_row(dict(row)) for row in rows]


def delete_workspace_rows(connection, tables: Iterable[Table], workspace_id: int) -> None:
    for table in tables:
        connection.execute(delete(table).where(table.c.workspace_id == workspace_id))
