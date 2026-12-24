"""first-run workspace setup, team invitations and resource ownership

Revision ID: f1a2b3c4d5e6
Revises: e8f9a0b1c2d3
Create Date: 2026-12-24 14:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "f1a2b3c4d5e6"
down_revision: Union[str, None] = "e8f9a0b1c2d3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sources", sa.Column("owner_id", sa.Integer(), nullable=True))
    op.add_column("jobs", sa.Column("owner_id", sa.Integer(), nullable=True))
    op.add_column("channels", sa.Column("owner_id", sa.Integer(), nullable=True))
    op.create_foreign_key("fk_sources_owner", "sources", "users", ["owner_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_jobs_owner", "jobs", "users", ["owner_id"], ["id"], ondelete="SET NULL")
    op.create_foreign_key("fk_channels_owner", "channels", "users", ["owner_id"], ["id"], ondelete="SET NULL")
    op.create_index("ix_sources_owner_id", "sources", ["owner_id"])
    op.create_index("ix_jobs_owner_id", "jobs", ["owner_id"])
    op.create_index("ix_channels_owner_id", "channels", ["owner_id"])
    op.create_table(
        "workspace",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("setup_completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "user_invites",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("email", sa.String(length=200), nullable=True),
        sa.Column("role", sa.String(length=16), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column("accepted_by_id", sa.Integer(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["accepted_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["created_by_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )


def downgrade() -> None:
    op.drop_table("user_invites")
    op.drop_table("workspace")
    op.drop_index("ix_channels_owner_id", table_name="channels")
    op.drop_index("ix_jobs_owner_id", table_name="jobs")
    op.drop_index("ix_sources_owner_id", table_name="sources")
    op.drop_constraint("fk_channels_owner", "channels", type_="foreignkey")
    op.drop_constraint("fk_jobs_owner", "jobs", type_="foreignkey")
    op.drop_constraint("fk_sources_owner", "sources", type_="foreignkey")
    op.drop_column("channels", "owner_id")
    op.drop_column("jobs", "owner_id")
    op.drop_column("sources", "owner_id")
