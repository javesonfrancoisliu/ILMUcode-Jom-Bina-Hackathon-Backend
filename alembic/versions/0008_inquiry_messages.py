from __future__ import annotations

from alembic import op
from app.models.inquiry import InquiryMessage

revision = "0008_inquiry_messages"
down_revision = "0007_university_coords"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    InquiryMessage.__table__.create(bind=bind, checkfirst=True)


def downgrade() -> None:
    bind = op.get_bind()
    InquiryMessage.__table__.drop(bind=bind, checkfirst=True)
