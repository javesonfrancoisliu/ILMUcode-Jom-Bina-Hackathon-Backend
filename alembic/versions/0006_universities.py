"""add universities directory

Revision ID: 0006_universities
Revises: 0005_chat_sessions

``0001_initial`` uses ``Base.metadata.create_all``, so a brand-new database
already gets the ``universities`` table from the current models. The guarded
create keeps this revision safe for databases created before the table
existed, and the seed insert skips rows that already exist.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy.dialects.postgresql import insert as pg_insert

from app.models.university import University
from app.services.universities import catalog_rows

revision = "0006_universities"
down_revision = "0005_chat_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Create the universities table and seed the catalog."""
    bind = op.get_bind()
    University.__table__.create(bind=bind, checkfirst=True)
    bind.execute(
        pg_insert(University)
        .values(catalog_rows())
        .on_conflict_do_nothing(index_elements=["id"])
    )


def downgrade() -> None:
    """Drop the universities table."""
    University.__table__.drop(bind=op.get_bind(), checkfirst=True)
