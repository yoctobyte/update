"""Automatic handling of removal requests: temporary holds, triage, mail.

Revision ID: 0029
Revises: 0028
"""
from alembic import op
import sqlalchemy as sa

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "article_holds",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("article_id", sa.Integer, sa.ForeignKey("articles.id"), nullable=False, index=True),
        sa.Column("request_id", sa.Integer, sa.ForeignKey("removal_requests.id"), index=True),
        sa.Column("automatic", sa.Boolean, nullable=False),
        sa.Column("saved", sa.Text),
        sa.Column("created_at", sa.DateTime),
        sa.Column("ended", sa.String(10)),
        sa.Column("ended_at", sa.DateTime),
    )
    op.add_column("removal_requests", sa.Column("triage", sa.String(10)))
    op.add_column("removal_requests", sa.Column("triage_reason", sa.Text))
    op.add_column("removal_requests", sa.Column("confirmed_at", sa.DateTime))
    op.add_column("removal_requests", sa.Column("notified_at", sa.DateTime))
    # Requests from before this version are handled by hand: no judging, no mail.
    op.execute("UPDATE removal_requests SET triage='human', triage_reason='van voor de automatische afhandeling', "
               "confirmed_at=CURRENT_TIMESTAMP, notified_at=CURRENT_TIMESTAMP")


def downgrade():
    for name in ("notified_at", "confirmed_at", "triage_reason", "triage"):
        op.drop_column("removal_requests", name)
    op.drop_table("article_holds")
