"""add internal match-run diagnostics

Revision ID: 0004_match_diagnostics
Revises: 0003_inquiries_credits

Diagnostics are internal: fallback reason, validation warnings and rewrite
counts. They are not exposed by the public match API.

``0001_initial`` uses ``Base.metadata.create_all``, so a brand-new database
already has the column from the current model. The guarded DDL keeps this
revision safe for databases created before the column existed.
"""

from __future__ import annotations

from alembic import op

revision = "0004_match_diagnostics"
down_revision = "0003_inquiries_credits"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the internal match-run diagnostics column."""
    op.execute("ALTER TABLE match_runs ADD COLUMN IF NOT EXISTS diagnostics JSONB")
    op.execute("UPDATE match_runs SET diagnostics = '{}'::jsonb WHERE diagnostics IS NULL")
    op.execute("ALTER TABLE match_runs ALTER COLUMN diagnostics SET NOT NULL")


def downgrade() -> None:
    """Drop the diagnostics column."""
    op.execute("ALTER TABLE match_runs DROP COLUMN IF EXISTS diagnostics")
