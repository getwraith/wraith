#!/usr/bin/env python3
"""Create a portable JSON backup of one Wraith workspace.

Examples:
    python3 scripts/backup_workspace.py --workspace default --output backups/default.json
    docker compose exec -T api python scripts/backup_workspace.py --workspace-id 2 --output /tmp/ws2.json

The backup contains workspace-owned content rows (sources, jobs, channels,
runs, items, revisions, samples, deliveries, audit/invite/oauth rows) and
workspace-scoped personal tokens. Encrypted fields (webhook URLs, custom
headers, signing secrets) stay encrypted: restore with the same SESSION_SECRET.
Instance-level tables (users, workspace metadata, members, proxies, global
settings) are not part of a workspace backup.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from workspace_backup_common import (  # noqa: E402
    FORMAT,
    database_url,
    engine_for,
    read_workspace_rows,
    reflected_tables,
    resolve_workspace,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    identity = parser.add_mutually_exclusive_group()
    identity.add_argument("--workspace-slug", "--workspace", dest="slug", help="Workspace slug (for example default)")
    identity.add_argument("--workspace-id", type=int, help="Workspace id")
    parser.add_argument("--output", "-o", required=True, help="Output JSON file path")
    parser.add_argument("--database-url", default=database_url(), help="SQLAlchemy database URL (defaults to WRAITH_DATABASE_URL)")
    args = parser.parse_args()

    engine = engine_for(args.database_url)
    with engine.connect() as connection:
        workspace = resolve_workspace(connection, workspace_id=args.workspace_id, slug=args.slug)
        tables = reflected_tables(engine)
        # Reflect on the live connection so newly added tables/columns are included.
        from sqlalchemy import MetaData

        metadata = MetaData()
        metadata.reflect(bind=connection)
        tables = {name: metadata.tables[name] for name in reflected_tables(engine)}
        payload = {
            "format": FORMAT,
            "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "source_workspace": {
                "id": workspace["id"],
                "name": workspace.get("name"),
                "slug": workspace.get("slug"),
            },
            "tables": {
                name: read_workspace_rows(connection, table, workspace["id"])
                for name, table in tables.items()
            },
        }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(output, 0o600)
    except OSError:
        pass
    counts = {name: len(rows) for name, rows in payload["tables"].items() if rows}
    print(f"Backed up workspace {workspace['slug']!r} (id {workspace['id']}) to {output}")
    print("Rows: " + (", ".join(f"{name}={count}" for name, count in counts.items()) or "none"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
