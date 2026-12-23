"""Durable market monitoring, notifications, quotes and scoped execution."""

from alembic import op
import sqlalchemy as sa

revision = "0021_event_monitor"
down_revision = "0020_broker_submission"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "discord_deliveries",
        sa.Column("id", sa.String(length=32), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("generation", sa.String(length=32), nullable=False),
        sa.Column("event_id", sa.String(length=128), nullable=False),
        sa.Column("revision_id", sa.String(length=128), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("digest", sa.Boolean(), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("message_id", sa.String(length=20), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "event_id", "revision_id"),
    )
    op.create_index("ix_discord_pending", "discord_deliveries", ["state", "received_at"], unique=False)
    op.create_table(
        "discord_destinations",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("generation", sa.String(length=32), nullable=False),
        sa.Column("encrypted_url", sa.Text(), nullable=True),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("next_due", sa.DateTime(timezone=True), nullable=False),
        sa.Column("budget_day", sa.Date(), nullable=False),
        sa.Column("attempts_today", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_table(
        "event_findings",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("event_id", sa.String(length=64), nullable=False),
        sa.Column("material_key", sa.String(length=64), nullable=False),
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("alert_id", sa.String(length=36), nullable=True),
        sa.Column("symbol", sa.String(length=16), nullable=False),
        sa.Column("kind", sa.String(length=24), nullable=False),
        sa.Column("verification", sa.String(length=24), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("alerted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease", sa.String(length=36), nullable=True),
        sa.Column("leased_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("assessment", sa.JSON(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "material_key", name="uq_owner_material"),
    )
    op.create_index(op.f("ix_event_findings_alerted_at"), "event_findings", ["alerted_at"], unique=False)
    op.create_index(op.f("ix_event_findings_event_id"), "event_findings", ["event_id"], unique=False)
    op.create_index(op.f("ix_event_findings_ready_at"), "event_findings", ["ready_at"], unique=False)
    op.create_index(op.f("ix_event_findings_revision_id"), "event_findings", ["revision_id"], unique=False)
    op.create_index(op.f("ix_event_findings_user_id"), "event_findings", ["user_id"], unique=False)
    op.create_table(
        "event_work",
        sa.Column("revision_id", sa.String(length=36), nullable=False),
        sa.Column("article_id", sa.String(length=36), nullable=False),
        sa.Column("owner", sa.String(length=36), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("issuer", sa.String(length=128), nullable=True),
        sa.Column("official", sa.Boolean(), nullable=False),
        sa.Column("manual", sa.Boolean(), nullable=False),
        sa.Column("notify", sa.Boolean(), nullable=False),
        sa.Column("state", sa.String(length=24), nullable=False),
        sa.Column("event_id", sa.String(length=64), nullable=True),
        sa.Column("origin", sa.String(length=64), nullable=True),
        sa.Column("verification", sa.String(length=24), nullable=True),
        sa.PrimaryKeyConstraint("revision_id"),
    )
    op.create_index(op.f("ix_event_work_article_id"), "event_work", ["article_id"], unique=False)
    op.create_index(op.f("ix_event_work_event_id"), "event_work", ["event_id"], unique=False)
    op.create_index(op.f("ix_event_work_received_at"), "event_work", ["received_at"], unique=False)
    op.create_index(op.f("ix_event_work_state"), "event_work", ["state"], unique=False)
    op.create_table(
        "source_budgets",
        sa.Column("host", sa.String(length=253), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("used", sa.Integer(), nullable=False),
        sa.Column("next_request", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("host"),
    )
    op.create_table(
        "event_mandates",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("account_id", sa.String(length=36), nullable=False),
        sa.Column("session_id", sa.String(length=64), nullable=False),
        sa.Column("specification", sa.JSON(), nullable=False),
        sa.Column("details_hash", sa.String(length=64), nullable=False),
        sa.Column("approval", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("risk", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reconciled_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_event_mandates_user_id"), "event_mandates", ["user_id"], unique=False)
    op.create_table(
        "market_quotes",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("symbol", sa.String(length=10), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observation", sa.JSON(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_quote_history", "market_quotes", ["user_id", "symbol", "received_at"], unique=False)
    op.create_table(
        "source_consents",
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id"),
    )
    op.create_table(
        "event_decisions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("mandate_id", sa.String(length=36), nullable=True),
        sa.Column("revision_id", sa.String(length=128), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("evidence_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("reason", sa.String(length=80), nullable=True),
        sa.Column("order", sa.JSON(), nullable=True),
        sa.Column("fills", sa.JSON(), nullable=False),
        sa.Column("intent_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["intent_id"],
            ["broker_submission_intents.id"],
        ),
        sa.ForeignKeyConstraint(
            ["mandate_id"],
            ["event_mandates.id"],
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("intent_id"),
        sa.UniqueConstraint("user_id", "revision_id", name="uq_owner_event_revision"),
    )
    op.create_index(op.f("ix_event_decisions_mandate_id"), "event_decisions", ["mandate_id"], unique=False)
    op.create_index(op.f("ix_event_decisions_status"), "event_decisions", ["status"], unique=False)
    op.create_index(op.f("ix_event_decisions_user_id"), "event_decisions", ["user_id"], unique=False)


def downgrade():
    raise RuntimeError("Preserve unresolved orders and notification history. Restore a verified backup.")
