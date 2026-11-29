"""Portal expiry clock and download counters on deliveries only.

Additive and re-runnable. Backfill touches active ``deliveries`` rows and no
other table: a natural publication+30d that falls before 2026-12-29 is lifted
to the end of that day in Argentina. Republication is not rewritten here.

The shared portal database (``DELIVERIES_DATABASE_URL``) must receive this
revision before any API that maps the new columns starts against it.
``ADD COLUMN`` is guarded so a later environment can reach the same revision
after the columns were installed ahead of it.

Revision ID: c0a7e3b91d54
Revises: a7c3e9f1b5d2
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


revision: str = "c0a7e3b91d54"
down_revision: Union[str, Sequence[str], None] = "a7c3e9f1b5d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = (
    ("expires_at", sa.DateTime(timezone=True), True, None),
    ("download_count", sa.Integer(), False, "0"),
    ("first_downloaded_at", sa.DateTime(timezone=True), True, None),
    ("last_downloaded_at", sa.DateTime(timezone=True), True, None),
    ("notice_7d_sent_at", sa.DateTime(timezone=True), True, None),
    ("notice_1d_sent_at", sa.DateTime(timezone=True), True, None),
    ("removal_reason", sa.String(20), True, None),
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("deliveries"):
        return
    if bind.dialect.name == "postgresql":
        # The shared portal database can receive these statements before this
        # revision, and a later upgrade of that database must still succeed.
        op.execute("ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ")
        op.execute("ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS download_count INTEGER NOT NULL DEFAULT 0")
        op.execute("ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS first_downloaded_at TIMESTAMPTZ")
        op.execute("ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS last_downloaded_at TIMESTAMPTZ")
        op.execute("ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS notice_7d_sent_at TIMESTAMPTZ")
        op.execute("ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS notice_1d_sent_at TIMESTAMPTZ")
        op.execute("ALTER TABLE deliveries ADD COLUMN IF NOT EXISTS removal_reason VARCHAR(20)")
        op.execute("CREATE INDEX IF NOT EXISTS ix_deliveries_expires_at ON deliveries (expires_at)")
    else:
        present = {column["name"] for column in inspector.get_columns("deliveries")}
        for name, column_type, nullable, server_default in _COLUMNS:
            if name in present:
                continue
            op.add_column("deliveries", sa.Column(
                name, column_type, nullable=nullable, server_default=server_default,
            ))
        indexes = {index["name"] for index in inspector.get_indexes("deliveries")}
        if "ix_deliveries_expires_at" not in indexes:
            op.create_index("ix_deliveries_expires_at", "deliveries", ["expires_at"])
    from delivery_expiry import backfill_delivery_expirations
    backfill_delivery_expirations(bind)


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table("deliveries"):
        return
    indexes = {index["name"] for index in inspector.get_indexes("deliveries")}
    if "ix_deliveries_expires_at" in indexes:
        op.drop_index("ix_deliveries_expires_at", table_name="deliveries")
    present = {column["name"] for column in inspector.get_columns("deliveries")}
    for name, _column_type, _nullable, _server_default in reversed(_COLUMNS):
        if name in present:
            op.drop_column("deliveries", name)
