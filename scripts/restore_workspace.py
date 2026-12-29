#!/usr/bin/env python3
"""Restore a workspace backup created by scripts/backup_workspace.py.

By default the backup lands in the same workspace id. Use --target-workspace-id
(or --create-workspace to create it from the backup metadata) when restoring
into another workspace. Existing workspace-owned rows for the target workspace
are replaced in one transaction so the restored workspace matches the backup.

Restore into a fresh database/instance (or matching IDs) for disaster recovery;
if the target instance already has global rows with the same primary keys in
other workspaces, use a fresh instance or the workspace-scoped API export for
selective imports. Use --dry-run to validate the backup and print row counts.
"""
from __future__ import annotations

import argparse
import datetime
import json
import sys
from pathlib import Path

from sqlalchemy import MetaData, insert, select, func

sys.path.insert(0, str(Path(__file__).resolve().parent))
from workspace_backup_common import (  # noqa: E402
    TABLE_ORDER,
    database_url,
    delete_workspace_rows,
    deserialize_row,
    engine_for,
    load_backup,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("backup", help="Backup JSON produced by backup_workspace.py")
    parser.add_argument("--database-url", default=database_url(), help="SQLAlchemy database URL")
    parser.add_argument("--target-workspace-id", type=int, help="Restore into this existing workspace id")
    parser.add_argument("--create-workspace", action="store_true", help="Create the target workspace if it does not exist")
    parser.add_argument("--no-replace", action="store_true", help="Refuse to overwrite existing rows in the target workspace")
    parser.add_argument("--dry-run", action="store_true", help="Validate and report without writing")
    args = parser.parse_args()

    backup = load_backup(args.backup)
    source = backup.get("source_workspace") or {}
    source_id = int(source.get("id") or 0)
    target_id = args.target_workspace_id or source_id
    if target_id <= 0:
        raise SystemExit("Backup has no source workspace id; pass --target-workspace-id.")

    engine = engine_for(args.database_url)
    with engine.begin() as connection:
        metadata = MetaData()
        metadata.reflect(bind=connection)
        if "workspace" not in metadata.tables:
            raise SystemExit("The target database has no Wraith schema. Run migrations first.")
        workspace_table = metadata.tables["workspace"]
        target = connection.execute(select(workspace_table).where(workspace_table.c.id == target_id)).mappings().first()
        if target is None:
            if not args.create_workspace:
                raise SystemExit(f"Target workspace {target_id} does not exist; create it first or pass --create-workspace.")
            if args.dry_run:
                print(f"[dry-run] would create workspace id={target_id} slug={source.get('slug')!r}")
            else:
                now = datetime.datetime.now(datetime.timezone.utc)
                slug = str(source.get("slug") or f"workspace-{target_id}")[:80]
                clash = connection.execute(select(workspace_table).where(workspace_table.c.slug == slug)).first()
                if clash is not None:
                    slug = f"{slug}-restored-{target_id}"[:80]
                connection.execute(insert(workspace_table).values({
                    "id": target_id,
                    "name": str(source.get("name") or "Restored workspace")[:80],
                    "slug": slug,
                    "created_at": now,
                    "updated_at": now,
                }))
        tables = {name: metadata.tables[name] for name in TABLE_ORDER if name in metadata.tables and name in backup.get("tables", {})}

        existing_total = 0
        for table in tables.values():
            existing_total += int(connection.execute(
                select(table.c.workspace_id).where(table.c.workspace_id == target_id).limit(1)
            ).first() is not None)
        if existing_total and args.no_replace:
            raise SystemExit("Target workspace already contains data; rerun without --no-replace or use a fresh workspace.")

        # Delete children first, then insert parents first. Primary keys are
        # remapped on restore so a backup can land in another workspace (or in
        # a database that already has rows from other workspaces).
        if existing_total and not args.dry_run:
            delete_workspace_rows(connection, [tables[name] for name in reversed(TABLE_ORDER) if name in tables], target_id)

        id_maps: dict[str, dict[int, int]] = {}
        fk_columns = {
            "source_revisions": [("source_id", "sources")],
            "sample_snapshots": [("source_id", "sources")],
            "job_revisions": [("job_id", "jobs")],
            "job_sources": [("job_id", "jobs"), ("source_id", "sources")],
            "job_channels": [("job_id", "jobs"), ("channel_id", "channels")],
            "runs": [("source_id", "sources"), ("job_id", "jobs")],
            "run_sources": [("run_id", "runs"), ("source_id", "sources")],
            "items": [("source_id", "sources"), ("run_id", "runs")],
            "deliveries": [("channel_id", "channels"), ("job_id", "jobs"), ("run_id", "runs")],
            "delivery_batches": [("channel_id", "channels"), ("job_id", "jobs"), ("run_id", "runs")],
        }

        def remap_embedded(value, maps):
            if isinstance(value, dict):
                updated = {}
                for key, item in value.items():
                    if key in ("source_id", "job_id", "channel_id", "run_id") and isinstance(item, int) and maps.get(key):
                        updated[key] = maps[key].get(item, item)
                    else:
                        updated[key] = item
                return updated
            return value

        inserted = 0
        for name in TABLE_ORDER:
            table = tables.get(name)
            if table is None:
                continue
            columns = set(table.c.keys())
            has_id = "id" in columns and len(table.primary_key.columns) == 1
            current_max = 0
            if has_id:
                if args.dry_run:
                    current_max = int(connection.execute(select(func.coalesce(func.max(table.c.id), 0))).scalar() or 0)
                else:
                    current_max = int(connection.execute(select(func.coalesce(func.max(table.c.id), 0))).scalar() or 0)
            id_maps[name] = {}
            rows = []
            maps = {
                "source_id": id_maps.get("sources", {}),
                "job_id": id_maps.get("jobs", {}),
                "channel_id": id_maps.get("channels", {}),
                "run_id": id_maps.get("runs", {}),
            }
            for raw in backup["tables"].get(name, []):
                row = deserialize_row(raw)
                row["workspace_id"] = target_id
                if has_id and isinstance(row.get("id"), int):
                    old_id = row["id"]
                    current_max += 1
                    id_maps[name][old_id] = current_max
                    row["id"] = current_max
                for column_name, ref_table in fk_columns.get(name, []):
                    if row.get(column_name) is not None:
                        row[column_name] = id_maps.get(ref_table, {}).get(row[column_name], row[column_name])
                if name == "outbox_events" and isinstance(row.get("payload"), dict):
                    row["payload"] = remap_embedded(row["payload"], maps)
                if name == "audit_events" and row.get("entity_id") is not None and row.get("entity_type") in ("source", "job", "channel", "run"):
                    ref_table = {"source": "sources", "job": "jobs", "channel": "channels", "run": "runs"}[row["entity_type"]]
                    try:
                        row["entity_id"] = str(id_maps.get(ref_table, {}).get(int(row["entity_id"]), int(row["entity_id"])))
                    except (TypeError, ValueError):
                        pass
                row = {key: value for key, value in row.items() if key in columns}
                if row:
                    rows.append(row)
            if args.dry_run:
                inserted += len(rows)
                continue
            if rows:
                connection.execute(insert(table), rows)
                inserted += len(rows)
        # Keep the workspace sequence ahead of explicit restored ids.
        if not args.dry_run and connection.dialect.name == "postgresql":
            from sqlalchemy import text

            connection.execute(text("SELECT setval(pg_get_serial_sequence('workspace', 'id'), GREATEST((SELECT COALESCE(MAX(id), 1) FROM workspace), 1))"))

    if args.dry_run:
        print(f"[dry-run] would restore {inserted} row(s) into workspace {target_id}")
    else:
        print(f"Restored {inserted} row(s) into workspace {target_id} from {args.backup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
