"""Takedown rules: removed articles must not come back.

Revision ID: 0028
Revises: 0027
"""
from alembic import op
import sqlalchemy as sa

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "takedown_rules",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("pattern", sa.String(1000), nullable=False),
        sa.Column("reason", sa.Text),
        sa.Column("created_at", sa.DateTime),
        sa.UniqueConstraint("kind", "pattern"),
    )


def downgrade():
    op.drop_table("takedown_rules")
