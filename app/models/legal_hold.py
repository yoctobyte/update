"""Something that must be kept past its normal period, for a legal reason."""
from datetime import datetime, timezone
from ..extensions import db


class LegalHold(db.Model):
    __tablename__ = "legal_holds"

    KINDS = ("request", "article", "story", "contact", "opinion")

    id          = db.Column(db.Integer, primary_key=True)
    kind        = db.Column(db.String(10), nullable=False)
    object_id   = db.Column(db.Integer, nullable=False)
    reason      = db.Column(db.Text, nullable=False)
    review_on   = db.Column(db.Date, nullable=False)   # does the reason still exist?
    reminded_at = db.Column(db.DateTime)
    created_at  = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    ended_at    = db.Column(db.DateTime)               # NULL = still in force
