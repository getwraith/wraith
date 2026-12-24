"""professional channel signing, health and delivery attempt metadata

Revision ID: e8f9a0b1c2d3
Revises: d7e8f9a0b1c2
Create Date: 2026-12-24 13:00:00.000000
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "e8f9a0b1c2d3"
down_revision: Union[str, None] = "d7e8f9a0b1c2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("channels", sa.Column("signing_secret_enc", sa.Text(), nullable=True))
    op.add_column("channels", sa.Column("last_status", sa.String(length=16), nullable=True))
    op.add_column("channels", sa.Column("last_error", sa.Text(), nullable=True))
    op.add_column("channels", sa.Column("last_delivery_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("channels", sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("channels", sa.Column("last_failure_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("channels", sa.Column("last_test_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("channels", sa.Column("last_test_ok", sa.Boolean(), nullable=True))
    op.add_column("deliveries", sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("deliveries", sa.Column("duration_ms", sa.Integer(), nullable=True))
    op.add_column("deliveries", sa.Column("bytes_sent", sa.Integer(), nullable=True))
    op.add_column("deliveries", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("deliveries", "updated_at")
    op.drop_column("deliveries", "bytes_sent")
    op.drop_column("deliveries", "duration_ms")
    op.drop_column("deliveries", "attempts")
    op.drop_column("channels", "last_test_ok")
    op.drop_column("channels", "last_test_at")
    op.drop_column("channels", "last_failure_at")
    op.drop_column("channels", "last_success_at")
    op.drop_column("channels", "last_delivery_at")
    op.drop_column("channels", "last_error")
    op.drop_column("channels", "last_status")
    op.drop_column("channels", "signing_secret_enc")
