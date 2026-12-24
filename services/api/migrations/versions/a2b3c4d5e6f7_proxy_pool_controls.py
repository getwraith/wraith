"""proxy pool selection, health scoring, sticky sessions and egress metrics

Revision ID: a2b3c4d5e6f7
Revises: f1a2b3c4d5e6
Create Date: 2026-12-24 16:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "a2b3c4d5e6f7"
down_revision: Union[str, None] = "f1a2b3c4d5e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("sources", sa.Column("proxy_selector", sa.String(length=120), nullable=False, server_default=""))
    op.add_column("jobs", sa.Column("proxy_session", sa.String(length=16), nullable=False, server_default="rotate"))
    op.add_column("runs", sa.Column("egress_metrics", sa.JSON(), nullable=True))
    op.add_column("proxy_endpoints", sa.Column("provider", sa.String(length=80), nullable=False, server_default=""))
    op.add_column("proxy_endpoints", sa.Column("tags", sa.String(length=255), nullable=False, server_default=""))
    op.add_column("proxy_endpoints", sa.Column("country", sa.String(length=16), nullable=False, server_default=""))
    op.add_column("proxy_endpoints", sa.Column("asn", sa.String(length=80), nullable=False, server_default=""))
    op.add_column("proxy_endpoints", sa.Column("success_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("proxy_endpoints", sa.Column("failure_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("proxy_endpoints", sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("proxy_endpoints", sa.Column("cooldown_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("proxy_endpoints", sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("proxy_endpoints", sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for table, columns in (
        ("proxy_endpoints", ("last_failure_at", "last_success_at", "cooldown_until", "consecutive_failures", "failure_count", "success_count", "asn", "country", "tags", "provider")),
        ("runs", ("egress_metrics",)),
        ("jobs", ("proxy_session",)),
        ("sources", ("proxy_selector",)),
    ):
        for column in columns:
            op.drop_column(table, column)
