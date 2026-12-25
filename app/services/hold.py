"""Temporarily hide an article until an editor has looked at a removal request.

Listings, search and lanes only show articles with a summary, so a hold moves the texts
into ArticleHold.saved and `show_again` puts them back. All fetched copies of the same
URL go together. For good: `remove`, which hands over to the takedown service.
"""
import json
import logging
import re
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlparse

from ..config import Config
from ..extensions import db
from ..models import Article, ArticleHold, FrontpageItem, NewsLaneItem, Story
from .takedown import add_rule, take_down

logger = logging.getLogger(__name__)

HIDDEN_TITLE = "Tijdelijk niet beschikbaar"
_ARTICLE = ("title", "summary", "skip_extraction", "frontpage_worthy")
_STORY = ("title", "description", "further_reading", "status")


def active(article_id: int) -> ArticleHold | None:
    return ArticleHold.query.filter_by(article_id=article_id, ended=None).first()


def _copies(article: Article) -> list[Article]:
    return Article.query.filter_by(url=article.url).order_by(Article.id).all()


def hide(article: Article, *, request_id: int | None = None, automatic: bool = False) -> int:
    """Hide the article and its copies; returns how many were hidden. The caller commits."""
    todo = [a for a in _copies(article) if not active(a.id)]
    ids = {a.id for a in todo}
    for a in todo:
        saved = {k: getattr(a, k) for k in _ARTICLE}
        saved["stories"] = []
        for story in a.stories:
            saved["stories"].append({"id": story.id, **{k: getattr(story, k) for k in _STORY}})
        db.session.add(ArticleHold(article_id=a.id, request_id=request_id, automatic=automatic,
                                   saved=json.dumps(saved, ensure_ascii=False)))
    for story in {s for a in todo for s in a.stories}:
        rest = next((x for x in story.articles if x.summary and x.id not in ids), None)
        # Written from this article too; with enough other articles the scheduler writes a new one.
        story.title = rest.title if rest else "Verhaal"
        story.description = story.further_reading = None
        if not rest:
            story.status = "suggested"
            NewsLaneItem.query.filter_by(story_id=story.id).delete()
    for a in todo:
        a.title, a.summary, a.skip_extraction, a.frontpage_worthy = HIDDEN_TITLE, None, True, False
        FrontpageItem.query.filter_by(article_id=a.id).delete()
        NewsLaneItem.query.filter_by(article_id=a.id).delete()
    logger.info("Hid article(s) %s", sorted(ids))
    return len(todo)


def _restore(hold: ArticleHold, ended: str) -> None:
    saved = json.loads(hold.saved)
    for k in _ARTICLE:
        setattr(hold.article, k, saved[k])
    for old in saved["stories"]:
        story = db.session.get(Story, old["id"])
        # A story that got a new text in the meantime keeps it.
        if story is not None and story.description is None:
            for k in _STORY:
                setattr(story, k, old[k])
    hold.saved, hold.ended, hold.ended_at = None, ended, datetime.now(timezone.utc)


def _holds(article: Article) -> list[ArticleHold]:
    return [h for a in _copies(article) if (h := active(a.id))]


def show_again(article: Article) -> int:
    holds = _holds(article)
    for hold in holds:
        _restore(hold, "shown")
    return len(holds)


def block_pattern(url: str) -> str:
    """The part of a URL up to and including the item number (outlets change the rest)."""
    parts = urlparse(url)
    host, segments = parts.netloc.lower().removeprefix("www."), parts.path.split("/")
    for i, segment in enumerate(segments):
        if re.fullmatch(r"\d{4,}", segment) and not re.fullmatch(r"20\d\d", segment):
            return host + "/".join(segments[:i + 1]) + ("/" if i + 1 < len(segments) else "")
    if not parts.path.strip("/") and not parts.query:
        raise ValueError("this URL is a whole site, not one article")
    return host + parts.path + (f"?{parts.query}" if parts.query else "")


def remove(article: Article, reason: str) -> int:
    """Take the article and its copies down for good and block the URL. The caller commits."""
    pattern = block_pattern(article.url)
    for hold in _holds(article):
        _restore(hold, "removed")
    db.session.flush()
    copies = _copies(article)
    for a in copies:
        take_down(a)
    add_rule("url", pattern, reason)
    return len(copies)


def refresh_public_page(article_id: int, *slugs: str) -> None:
    """Ask the local web server for the page, so its cache drops the old copy now
    and not at the next visit. Best effort."""
    host = urlparse(Config.SITE_URL).netloc
    if not host:
        return
    for path in ["/", f"/nieuws/{article_id}", *(f"/nieuws/{article_id}/{s}" for s in slugs)]:
        try:
            req = urllib.request.Request(f"http://127.0.0.1{path}", headers={"Host": host})
            urllib.request.build_opener(_NoRedirect).open(req, timeout=5).close()
        except OSError:
            pass  # 404 and 410 land here too: that is the point


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None
