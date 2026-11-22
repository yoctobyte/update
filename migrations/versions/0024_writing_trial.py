"""Persist writing-model attribution without rewriting existing content.

Revision ID: 0024
Revises: 0023
"""
from alembic import op
import sqlalchemy as sa

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    # Native SQLite ADD COLUMN: no copy/rewrite of the multi-GB articles table.
    op.add_column("articles", sa.Column("summary_model", sa.String(16), nullable=True))
    op.add_column("stories", sa.Column("description_model", sa.String(16), nullable=True))


def downgrade():
    op.drop_column("stories", "description_model")
    op.drop_column("articles", "summary_model")
