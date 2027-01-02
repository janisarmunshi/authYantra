"""announcements: general messages to every user of an app (CountPanda's bell)

Written by a platform super user in the console and pushed to the app over its signed webhook; the row
records the latest delivery's outcome.

Revision ID: 014_announcements
Revises: 013_sessions_ended_at
Create Date: 2027-01-02 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "014_announcements"
down_revision = "013_sessions_ended_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("announcements"):
        return
    uid = postgresql.UUID(as_uuid=True)
    op.create_table(
        "announcements",
        sa.Column("id", uid, primary_key=True),
        sa.Column("app_id", uid, sa.ForeignKey("registered_apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("title", sa.String(80), nullable=False),
        sa.Column("body", sa.String(500), nullable=False),
        sa.Column("link_url", sa.String(500), nullable=True),
        sa.Column("link_label", sa.String(30), nullable=True),
        sa.Column("show_from", sa.DateTime(), nullable=True),
        sa.Column("show_until", sa.DateTime(), nullable=True),
        sa.Column("status", sa.String(10), nullable=False, server_default="draft"),
        sa.Column("delivery_status", sa.String(10), nullable=False, server_default="not_sent"),
        sa.Column("last_delivery_error", sa.String(300), nullable=True),
        sa.Column("created_by", uid, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("published_by", uid, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("withdrawn_by", uid, sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
        sa.Column("published_at", sa.DateTime(), nullable=True),
        sa.Column("withdrawn_at", sa.DateTime(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.text("now()")),
    )
    op.create_index("ix_announcements_app_id", "announcements", ["app_id"])


def downgrade() -> None:
    op.drop_index("ix_announcements_app_id", table_name="announcements")
    op.drop_table("announcements")
