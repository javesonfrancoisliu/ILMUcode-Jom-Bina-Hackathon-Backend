from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert

from alembic import op
from app.models.university import University
from app.services.universities import catalog_rows

revision = "0007_university_coords"
down_revision = "0006_universities"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    stmt = pg_insert(University).values(catalog_rows())
    bind.execute(
        stmt.on_conflict_do_update(
            index_elements=["id"],
            set_={
                "lat": sa.func.coalesce(University.lat, stmt.excluded.lat),
                "lng": sa.func.coalesce(University.lng, stmt.excluded.lng),
            },
            where=sa.or_(University.lat.is_(None), University.lng.is_(None)),
        )
    )


def downgrade() -> None:
    pass
