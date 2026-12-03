"""Add public attribution and idempotency to existing sales leads."""
from alembic import op
import sqlalchemy as sa

revision = "e6a3b0f412cd"
down_revision = "a7c3e9f1b5d2"
branch_labels = None
depends_on = None


# Record the first accepted interactive project in the transaction that creates
# or promotes it. This also covers bulk SQL status changes and deleted jobs.
def install_activations(inspector):
    if not inspector.has_table("platform_activations"):
        op.create_table("platform_activations",
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
            sa.Column("activated_at", sa.DateTime(timezone=True), nullable=False))
    eligible = ("NEW.campaign_id IS NULL AND NEW.workload_class = 'interactive' "
                "AND NEW.status IN ('queued','processing','transcribing','transcribing_queued',"
                "'transcribed_pending','transcribed','done','completed')")
    record = ("INSERT INTO platform_activations (user_id, activated_at) "
              "VALUES (NEW.user_id, CURRENT_TIMESTAMP) ON CONFLICT (user_id) DO NOTHING;")
    if op.get_bind().dialect.name == "postgresql":
        op.execute("CREATE FUNCTION genly_record_activation() RETURNS trigger LANGUAGE plpgsql AS $$ "
                   f"BEGIN {record} RETURN NEW; END; $$")
        op.execute(f"CREATE TRIGGER genly_first_project AFTER INSERT OR UPDATE OF status ON jobs "
                   f"FOR EACH ROW WHEN ({eligible}) EXECUTE FUNCTION genly_record_activation()")
    else:
        for suffix, event in [("insert", "INSERT"), ("status", "UPDATE OF status")]:
            op.execute(f"CREATE TRIGGER genly_first_project_{suffix} AFTER {event} ON jobs "
                       f"WHEN {eligible} BEGIN {record} END")
    op.execute("INSERT INTO platform_activations (user_id, activated_at) "
               "SELECT jobs.user_id, min(jobs.created_at) FROM jobs JOIN users ON users.id=jobs.user_id "
               "WHERE jobs.created_at IS NOT NULL AND " + eligible.replace("NEW.", "jobs.") +
               " GROUP BY jobs.user_id ON CONFLICT (user_id) DO NOTHING")


def upgrade():
    # Fresh installations may already contain the current ORM schema.
    table = "sales_leads"
    inspector = sa.inspect(op.get_bind())
    install_activations(inspector)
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
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER genly_first_project ON jobs")
        op.execute("DROP FUNCTION genly_record_activation()")
    else:
        for suffix in ("insert", "status"):
            op.execute(f"DROP TRIGGER genly_first_project_{suffix}")
    op.drop_table("platform_activations")
    op.drop_table("marketing_counts")
    # A binary rollback keeps the additive columns and historical attribution.
    # Table recreation also handles SQLite's unnamed unique constraint.
    with op.batch_alter_table("sales_leads", recreate="auto") as batch:
        indexes = sa.inspect(op.get_bind()).get_indexes("sales_leads")
        if any(idx["name"] == "uq_sales_leads_attempt" for idx in indexes):
            batch.drop_index("uq_sales_leads_attempt")
        for name in ["entry_page", "language", "source", "modality", "idempotency_key"]:
            batch.drop_column(name)
