"""add inquiries, quotes, plans, subscriptions and credit_entries

Revision ID: 0003_inquiries_credits
Revises: 0002_contact_requests
Create Date: 2026-12-03

``0001_initial`` uses ``Base.metadata.create_all``, so a brand-new database
already gets these tables from the current models. ``checkfirst=True`` makes
this revision safe for both fresh databases and databases created before the
models existed.
"""

from __future__ import annotations

from sqlalchemy import text

from alembic import op
from app.models.billing import CreditEntry, Plan, Subscription
from app.models.inquiry import Inquiry, Quote

revision = "0003_inquiries_credits"
down_revision = "0002_contact_requests"
branch_labels = None
depends_on = None

PLAN_SEEDS = (
    {"id": "free", "name": "Free", "listing_limit": 5, "quote_allowance": 10},
    {"id": "starter", "name": "Starter", "listing_limit": 15, "quote_allowance": 30},
    {"id": "pro", "name": "Pro", "listing_limit": 40, "quote_allowance": 100},
    {"id": "agency", "name": "Agency", "listing_limit": 100, "quote_allowance": 300},
)


def upgrade() -> None:
    """Add plans, subscriptions, credits, inquiries and quotes."""
    bind = op.get_bind()
    Plan.__table__.create(bind=bind, checkfirst=True)
    Subscription.__table__.create(bind=bind, checkfirst=True)
    CreditEntry.__table__.create(bind=bind, checkfirst=True)
    Inquiry.__table__.create(bind=bind, checkfirst=True)
    Quote.__table__.create(bind=bind, checkfirst=True)

    for plan in PLAN_SEEDS:
        bind.execute(
            text(
                "INSERT INTO plans (id, name, listing_limit, quote_allowance, created_at) "
                "VALUES (:id, :name, :listing_limit, :quote_allowance, now()) "
                "ON CONFLICT (id) DO NOTHING"
            ),
            plan,
        )


def downgrade() -> None:
    """Drop the inquiry, quote and credit tables."""
    bind = op.get_bind()
    Quote.__table__.drop(bind=bind, checkfirst=True)
    Inquiry.__table__.drop(bind=bind, checkfirst=True)
    CreditEntry.__table__.drop(bind=bind, checkfirst=True)
    Subscription.__table__.drop(bind=bind, checkfirst=True)
    Plan.__table__.drop(bind=bind, checkfirst=True)
