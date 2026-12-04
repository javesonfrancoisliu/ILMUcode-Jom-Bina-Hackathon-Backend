"""add chat sessions, messages and match-run context

Revision ID: 0005_chat_sessions
Revises: 0004_match_diagnostics

``0001_initial`` uses ``Base.metadata.create_all``, so a brand-new database
already gets the chat tables and the ``match_runs.context`` column from the
current models. The guarded DDL keeps this revision safe for older databases.
"""

from __future__ import annotations

from alembic import op
from app.models.chat import ChatMessage, ChatSession

revision = "0005_chat_sessions"
down_revision = "0004_match_diagnostics"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the run context snapshot and the chat tables."""
    op.execute("ALTER TABLE match_runs ADD COLUMN IF NOT EXISTS context JSONB")
    op.execute("UPDATE match_runs SET context = '{}'::jsonb WHERE context IS NULL")
    op.execute("ALTER TABLE match_runs ALTER COLUMN context SET NOT NULL")

    bind = op.get_bind()
    ChatSession.__table__.create(bind=bind, checkfirst=True)
    ChatMessage.__table__.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    """Drop the chat tables and the run context snapshot."""
    bind = op.get_bind()
    ChatMessage.__table__.drop(bind=bind, checkfirst=True)
    ChatSession.__table__.drop(bind=bind, checkfirst=True)
    op.execute("ALTER TABLE match_runs DROP COLUMN IF EXISTS context")
