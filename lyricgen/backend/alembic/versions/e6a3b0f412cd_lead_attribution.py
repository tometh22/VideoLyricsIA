"""Add public attribution and idempotency to existing sales leads."""
from alembic import op
import sqlalchemy as sa

revision = "e6a3b0f412cd"
down_revision = "a7c3e9f1b5d2"
branch_labels = None
depends_on = None


def upgrade():
    # Fresh installations may already contain the current ORM schema.
    table = "sales_leads"
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table("marketing_counts"):
        op.create_table("marketing_counts",
            sa.Column("day", sa.Date(), primary_key=True),
            sa.Column("action", sa.String(24), primary_key=True),
            sa.Column("page", sa.String(120), primary_key=True),
            sa.Column("source", sa.String(16), primary_key=True),
            sa.Column("total", sa.Integer(), nullable=False))
    columns = {col["name"] for col in inspector.get_columns(table)}
    for name, size in [("entry_page", 120), ("language", 2), ("source", 16),
                       ("modality", 16), ("idempotency_key", 36)]:
        if name not in columns:
            op.add_column(table, sa.Column(name, sa.String(size), nullable=True))
    unique = inspector.get_unique_constraints(table) + inspector.get_indexes(table)
    if not any(item["column_names"] == ["idempotency_key"] and item.get("unique", True) for item in unique):
        op.create_index("uq_sales_leads_attempt", table, ["idempotency_key"], unique=True)


def downgrade():
    op.drop_table("marketing_counts")
    # A binary rollback keeps the additive columns and historical attribution.
    # Table recreation also handles SQLite's unnamed unique constraint.
    with op.batch_alter_table("sales_leads", recreate="auto") as batch:
        indexes = sa.inspect(op.get_bind()).get_indexes("sales_leads")
        if any(idx["name"] == "uq_sales_leads_attempt" for idx in indexes):
            batch.drop_index("uq_sales_leads_attempt")
        for name in ["entry_page", "language", "source", "modality", "idempotency_key"]:
            batch.drop_column(name)
