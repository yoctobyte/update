"""An article that is temporarily hidden, with what is needed to show it again."""
from datetime import datetime, timezone
from ..extensions import db


class ArticleHold(db.Model):
    __tablename__ = "article_holds"

    id          = db.Column(db.Integer, primary_key=True)
    article_id  = db.Column(db.Integer, db.ForeignKey("articles.id"), nullable=False, index=True)
    request_id  = db.Column(db.Integer, db.ForeignKey("removal_requests.id"), index=True)
    automatic   = db.Column(db.Boolean, nullable=False, default=False)
    saved       = db.Column(db.Text)      # JSON: the original texts; emptied when the hold ends
    created_at  = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    # 'shown' = put back by the editors, 'removed' = taken down for good; NULL = still hidden
    ended       = db.Column(db.String(10))
    ended_at    = db.Column(db.DateTime)

    article = db.relationship("Article")
