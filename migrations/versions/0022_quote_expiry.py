"""Index the oldest observations first for bounded, cross-owner expiry."""

from alembic import op

revision = "0022_quote_expiry"
down_revision = "0021_event_monitor"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_quote_expiry", "market_quotes", ["received_at", "id"])


def downgrade():
    op.drop_index("ix_quote_expiry", table_name="market_quotes")
