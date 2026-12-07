from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0009_user_role_locked"
down_revision = "0008_inquiry_messages"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_columns = {col["name"] for col in inspector.get_columns("users")}
    if "role_locked" not in existing_columns:
        op.add_column(
            "users",
            sa.Column(
                "role_locked",
                sa.Boolean(),
                nullable=False,
                server_default=sa.text("false"),
            ),
        )
    op.execute(
        sa.text(
            """
            UPDATE users
            SET role_locked = true
            WHERE role IN ('agent', 'admin')
               OR EXISTS (SELECT 1 FROM student_profiles WHERE student_profiles.user_id = users.id)
               OR EXISTS (SELECT 1 FROM agent_profiles WHERE agent_profiles.user_id = users.id)
               OR EXISTS (SELECT 1 FROM match_runs WHERE match_runs.student_id = users.id)
               OR EXISTS (SELECT 1 FROM inquiries WHERE inquiries.student_id = users.id)
            """
        )
    )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_columns = {col["name"] for col in inspector.get_columns("users")}
    if "role_locked" in existing_columns:
        op.drop_column("users", "role_locked")
