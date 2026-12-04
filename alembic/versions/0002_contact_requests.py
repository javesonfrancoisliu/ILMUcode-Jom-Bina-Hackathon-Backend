"""add contact_requests

Revision ID: 0002_contact_requests
Revises: 0001_initial
Create Date: 2026-12-03

``0001_initial`` uses ``Base.metadata.create_all``, so a brand-new database
already gets this table from the current models. ``checkfirst=True`` makes this
revision safe for both fresh databases and databases created before the model
existed.
"""

from __future__ import annotations

from alembic import op
from app.models.contact import ContactRequest

revision = "0002_contact_requests"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    """Add the contact_requests table if it is missing."""
    ContactRequest.__table__.create(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    """Drop the contact_requests table."""
    ContactRequest.__table__.drop(bind=op.get_bind(), checkfirst=True)
