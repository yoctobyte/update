"""Takedown: remove an article for good after a removal request.

The article row stays as an empty tombstone, so its id answers 410 Gone and its URL
hash still blocks a refetch. Outlets republish an item under a new URL slug, which the
hash misses, so TakedownRule also matches on a part of the URL or on words in the text.

Rules can hold personal data: keep them in the database, never in the repository.
"""
import json
import logging
import os
import re
from datetime import datetime, timezone

from sqlalchemy import event

from ..config import Config
from ..extensions import db
from ..models import Article, FrontpageItem, NewsLaneItem, Story, StoryMergeLog, TakedownRule

logger = logging.getLogger(__name__)


def matching_rule(url: str | None, *texts: str | None) -> TakedownRule | None:
    url = (url or "").lower()
    text = " ".join(t for t in texts if t).lower()
    for rule in TakedownRule.query.order_by(TakedownRule.id).all():
        if rule.kind == "url" and rule.pattern.lower() in url:
            return rule
        if rule.kind == "words":
            words = rule.pattern.lower().split()
            if words and all(re.search(rf"(?<!\w){re.escape(w)}(?!\w)", text) for w in words):
                return rule
    return None


def is_blocked(article: Article) -> bool:
    return matching_rule(article.url, article.title, article.extracted_text, article.summary) is not None


@event.listens_for(db.session, "before_flush")
def _never_store_blocked_text(session, _context, _instances) -> None:
    """Hard stop: text that matches a takedown rule is not stored as publishable,
    whichever code (rewrite, reuse, story description, admin) wrote it."""
    changed = [o for o in session.new.union(session.dirty) if isinstance(o, (Article, Story))]
    for obj in changed:
        if isinstance(obj, Article):
            if obj.summary is not None and matching_rule(obj.url, obj.title, obj.summary):
                obj.summary, obj.skip_extraction = None, True
                logger.warning("Blocked publication of article %s (takedown rule)", obj.id)
        elif matching_rule(None, obj.title, obj.description, obj.further_reading):
            obj.title, obj.description, obj.further_reading = "Verhaal", None, None
            obj.status = "suggested"
            logger.warning("Blocked publication of story %s (takedown rule)", obj.id)


def add_rule(kind: str, pattern: str, reason: str | None = None) -> TakedownRule:
    pattern = pattern.strip()
    if kind not in ("url", "words") or len(pattern) < 5:
        raise ValueError(f"invalid takedown rule: {kind} {pattern!r}")
    rule = TakedownRule.query.filter_by(kind=kind, pattern=pattern).first()
    if rule is None:
        rule = TakedownRule(kind=kind, pattern=pattern, reason=reason)
        db.session.add(rule)
    return rule


def _save_original(article: Article) -> None:
    """Private copy (0600, in the town's data dir) so a mistaken takedown can be undone."""
    folder = Config.town_config_path().parent / "takedowns"
    folder.mkdir(mode=0o700, exist_ok=True)
    data = {c.name: getattr(article, c.name) for c in Article.__table__.columns if c.name != "embedding"}
    data["topics"] = [t.name for t in article.topics]
    data["stories"] = [{"id": s.id, "title": s.title, "description": s.description,
                        "status": s.status} for s in article.stories]
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    fd = os.open(folder / f"{article.id}-{stamp}.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, default=str)


def take_down(article: Article) -> None:
    """Empty the article and everything derived from it. The caller commits."""
    _save_original(article)
    for story in list(article.stories):
        article.stories.remove(story)
        if story.articles:
            # Written from this article too: drop it, the scheduler writes a new one.
            story.description = story.further_reading = None
            if story.title == article.title:
                story.title = next((a.title for a in story.articles if a.id != article.id), "Verhaal")
        else:
            NewsLaneItem.query.filter_by(story_id=story.id).delete()
            StoryMergeLog.query.filter_by(story_id=story.id).delete()
            story.topics = []
            db.session.delete(story)
    article.topics = []
    article.edition_topics = []
    article.edition_categories = []
    FrontpageItem.query.filter_by(article_id=article.id).delete()
    NewsLaneItem.query.filter_by(article_id=article.id).delete()
    StoryMergeLog.query.filter_by(article_id=article.id).delete()
    for table in ("suggested_topic_articles", "event_articles", "article_embeddings", "article_embeddings_norm"):
        db.session.execute(db.text(f"DELETE FROM {table} WHERE article_id = :aid"), {"aid": article.id})
    article.title = "Verwijderd"
    article.extracted_text = article.short_text = article.summary = None
    article.embedding = article.input_hash = None
    article.frontpage_worthy = False
    article.skip_extraction = True
    logger.info("Took down article %d", article.id)
