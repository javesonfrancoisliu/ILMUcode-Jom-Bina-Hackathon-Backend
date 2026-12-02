"""initial schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-03

Uses the SQLAlchemy metadata so the first migration stays in lockstep with the
models while the project is being built. Regenerate with autogenerate before
deploying to a shared environment.
"""

from __future__ import annotations

from alembic import op

from app.models import Base

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(bind=op.get_bind())


def downgrade() -> None:
    Base.metadata.drop_all(bind=op.get_bind())
