"""multi-workspace tenancy, delivery enhancements and offboarding support

Revision ID: a7b8c9d0e1f2
Revises: a2b3c4d5e6f7
Create Date: 2026-12-25 12:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "a7b8c9d0e1f2"
down_revision: Union[str, None] = "a2b3c4d5e6f7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

JsonType = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

SCOPED_TABLES = (
    "sources",
    "source_revisions",
    "sample_snapshots",
    "items",
    "runs",
    "run_sources",
    "jobs",
    "job_revisions",
    "job_sources",
    "job_channels",
    "channels",
    "deliveries",
    "outbox_events",
    "audit_events",
    "user_invites",
    "oauth_clients",
    "oauth_codes",
)


def upgrade() -> None:
    dialect_name = op.get_context().dialect.name
    default_workspace_id = 1
    # 1. Promote the singleton workspace row to a first-class table and make
    # sure a default workspace exists even on a fresh database.
    op.add_column("workspace", sa.Column("slug", sa.String(length=80), nullable=True))
    op.add_column("workspace", sa.Column("owner_id", sa.Integer(), nullable=True))
    op.add_column("workspace", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key("fk_workspace_owner", "workspace", "users", ["owner_id"], ["id"], ondelete="SET NULL")
    op.execute(sa.text("""
        INSERT INTO workspace (id, name, slug, created_at, updated_at)
        SELECT 1, 'Wraith', 'default', now(), now()
        WHERE NOT EXISTS (SELECT 1 FROM workspace WHERE id = 1)
    """))
    op.execute(sa.text("UPDATE workspace SET slug = 'default' WHERE id = 1"))
    op.execute(sa.text("UPDATE workspace SET slug = 'workspace-' || id WHERE slug IS NULL OR slug = ''"))
    op.execute(sa.text("UPDATE workspace SET owner_id = (SELECT id FROM users WHERE role = 'admin' ORDER BY id LIMIT 1) WHERE owner_id IS NULL"))
    op.alter_column("workspace", "slug", existing_type=sa.String(length=80), nullable=False, server_default="default")
    op.create_unique_constraint("uq_workspace_slug", "workspace", ["slug"])
    op.create_index("ix_workspace_slug", "workspace", ["slug"], unique=True)
    if dialect_name == "postgresql":
        op.execute(sa.text("SELECT setval(pg_get_serial_sequence('workspace', 'id'), GREATEST((SELECT COALESCE(MAX(id), 1) FROM workspace), 1))"))

    # 2. Membership join table. Every existing user becomes a member of the
    # default workspace with their existing role and permissions.
    op.create_table(
        "workspace_members",
        sa.Column("workspace_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("permissions", JsonType, nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("workspace_id", "user_id"),
    )
    op.create_index("ix_workspace_members_user_id", "workspace_members", ["user_id"])
    op.execute(
        sa.text("""
            INSERT INTO workspace_members (workspace_id, user_id, role, permissions, created_at)
            SELECT 1, id, role, permissions, COALESCE(created_at, now()) FROM users
            ON CONFLICT (workspace_id, user_id) DO NOTHING
        """),
    )

    # 3. Add workspace_id to every workspace-owned table, backfill existing
    # rows to the default workspace, then make it non-null with an index/FK.
    for table in SCOPED_TABLES:
        op.add_column(table, sa.Column("workspace_id", sa.Integer(), nullable=True))
        op.execute(sa.text(f"UPDATE {table} SET workspace_id = {default_workspace_id} WHERE workspace_id IS NULL"))
        op.alter_column(table, "workspace_id", existing_type=sa.Integer(), nullable=False, server_default="1")
        op.create_foreign_key(f"fk_{table}_workspace", table, "workspace", ["workspace_id"], ["id"], ondelete="CASCADE")
        op.create_index(f"ix_{table}_workspace_id", table, ["workspace_id"])

    # 4. Name uniqueness becomes per workspace rather than global.
    for table, old_name, new_name in (
        ("sources", "sources_name_key", "uq_source_workspace_name"),
        ("jobs", "jobs_name_key", "uq_job_workspace_name"),
        ("channels", "channels_name_key", "uq_channel_workspace_name"),
    ):
        op.execute(f'ALTER TABLE {table} DROP CONSTRAINT IF EXISTS "{old_name}"')
        op.create_unique_constraint(new_name, table, ["workspace_id", "name"])

    # 5. Token workspace scoping and invitation workspace scoping.
    op.add_column("api_tokens", sa.Column("workspace_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_api_tokens_workspace", "api_tokens", "workspace", ["workspace_id"], ["id"], ondelete="CASCADE")
    op.create_index("ix_api_tokens_workspace_id", "api_tokens", ["workspace_id"])
    op.execute(sa.text("UPDATE api_tokens SET workspace_id = 1"))

    # 6. Channel and delivery enhancements.
    op.add_column("channels", sa.Column("previous_signing_secret_enc", sa.Text(), nullable=True))
    op.add_column("channels", sa.Column("previous_secret_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("channels", sa.Column("secret_expires_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("channels", sa.Column("secret_rotated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("channels", sa.Column("secret_reminder_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("channels", sa.Column("headers_enc", sa.Text(), nullable=True))
    op.add_column("channels", sa.Column("template", sa.Text(), nullable=True))
    op.add_column("channels", sa.Column("digest_window_start", sa.Integer(), nullable=True))
    op.add_column("channels", sa.Column("digest_window_end", sa.Integer(), nullable=True))
    op.add_column("channels", sa.Column("batch_window_minutes", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("channels", sa.Column("rate_limit_per_minute", sa.Integer(), nullable=False, server_default="0"))

    op.create_table(
        "delivery_batches",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("workspace_id", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("channel_id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=True),
        sa.Column("run_id", sa.Integer(), nullable=True),
        sa.Column("payload", JsonType, nullable=False),
        sa.Column("item_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivery_id", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspace.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["channel_id"], ["channels.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_delivery_batches_workspace_id", "delivery_batches", ["workspace_id"])
    op.create_index("ix_delivery_batches_channel_id", "delivery_batches", ["channel_id"])
    op.create_index("ix_delivery_batches_due_at", "delivery_batches", ["due_at"])

    # Existing build idempotency keys remain global; only new keys are scoped
    # by job/source ids in the route handlers.


def downgrade() -> None:
    op.drop_index("ix_delivery_batches_due_at", table_name="delivery_batches")
    op.drop_index("ix_delivery_batches_channel_id", table_name="delivery_batches")
    op.drop_index("ix_delivery_batches_workspace_id", table_name="delivery_batches")
    op.drop_table("delivery_batches")
    for column in (
        "rate_limit_per_minute",
        "batch_window_minutes",
        "digest_window_end",
        "digest_window_start",
        "template",
        "headers_enc",
        "secret_reminder_at",
        "secret_rotated_at",
        "secret_expires_at",
        "previous_secret_expires_at",
        "previous_signing_secret_enc",
    ):
        op.drop_column("channels", column)

    op.drop_index("ix_api_tokens_workspace_id", table_name="api_tokens")
    op.drop_constraint("fk_api_tokens_workspace", "api_tokens", type_="foreignkey")
    op.drop_column("api_tokens", "workspace_id")

    for table, old_name, new_name in (
        ("sources", "sources_name_key", "uq_source_workspace_name"),
        ("jobs", "jobs_name_key", "uq_job_workspace_name"),
        ("channels", "channels_name_key", "uq_channel_workspace_name"),
    ):
        op.drop_constraint(new_name, table, type_="unique")
        op.create_unique_constraint(old_name, table, ["name"])

    for table in reversed(SCOPED_TABLES):
        op.drop_index(f"ix_{table}_workspace_id", table_name=table)
        op.drop_constraint(f"fk_{table}_workspace", table, type_="foreignkey")
        op.drop_column(table, "workspace_id")

    op.drop_index("ix_workspace_members_user_id", table_name="workspace_members")
    op.drop_table("workspace_members")
    op.drop_index("ix_workspace_slug", table_name="workspace")
    op.drop_constraint("uq_workspace_slug", "workspace", type_="unique")
    op.drop_constraint("fk_workspace_owner", "workspace", type_="foreignkey")
    op.drop_column("workspace", "archived_at")
    op.drop_column("workspace", "owner_id")
    op.drop_column("workspace", "slug")
