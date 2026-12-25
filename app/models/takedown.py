"""Rules that keep removed articles from being fetched, summarised or shown again."""
from datetime import datetime, timezone
from ..extensions import db


class TakedownRule(db.Model):
    __tablename__ = "takedown_rules"

    id         = db.Column(db.Integer, primary_key=True)
    # 'url'   = pattern is a part of the article URL
    # 'words' = every word of the pattern occurs in the title or text
    kind       = db.Column(db.String(10), nullable=False)
    pattern    = db.Column(db.String(1000), nullable=False)
    reason     = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    __table_args__ = (db.UniqueConstraint("kind", "pattern"),)
