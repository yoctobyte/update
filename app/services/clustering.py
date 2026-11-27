"""Story clustering: auto-merge or suggest based on embedding similarity."""
import fcntl
import logging
import struct
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta

from ..extensions import db
from ..models import Article, Story, StoryMergeLog, article_stories
from ..config import Config

logger = logging.getLogger(__name__)


def _cosine_to_similarity(distance: float) -> float:
    """sqlite-vec returns cosine distance (0=identical, 2=opposite). Convert to 0-1 similarity."""
    return 1.0 - (distance / 2.0)


def _pack_embedding(raw_bytes: bytes) -> bytes:
    """Re-pack stored float32 bytes as sqlite-vec query format."""
    n = len(raw_bytes) // 4
    floats = struct.unpack(f"{n}f", raw_bytes)
    return struct.pack(f"{n}f", *floats)


def _lock_path():
    return Config.DATA_ROOT / Config.TOWN / "clustering.lock"


@contextmanager
def _single_run():
    """Yield True when this process holds the clustering lock, False when another run has it.

    Two runs (the cluster_stories job and the clustering after a fetch round, or the CLI)
    used to work through the same candidate list at once: each created a new story for the
    same article, or both merged it into one story (UNIQUE article_stories). The lock is a
    file lock, so it also covers separate processes."""
    with open(_lock_path(), "a") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _has_story(article_id: int) -> bool:
    return db.session.query(article_stories.c.article_id).filter(
        article_stories.c.article_id == article_id).first() is not None


def cluster_new_articles(app) -> None:
    """Process articles that have embeddings but no story assignment. Called from scheduler.

    Only one run at a time; a run that finds another in progress skips its turn, and the
    next round picks up what is left."""
    with _single_run() as mine:
        if not mine:
            logger.info("Clustering already running elsewhere, skipping this run")
            return
        _cluster_new_articles(app)


def _cluster_new_articles(app) -> None:
    with app.app_context():
        lookback = datetime.now(timezone.utc) - timedelta(days=Config.CLUSTER_LOOKBACK_DAYS)

        # Articles with embedding but not yet in any story
        assigned_ids = db.session.query(article_stories.c.article_id).subquery()
        candidates = (
            Article.query
            .filter(Article.embedding.isnot(None))
            .filter(Article.created_at >= lookback)
            .filter(~Article.id.in_(assigned_ids))
            .order_by(Article.created_at.asc())
            .all()
        )

        for article in candidates:
            # The list is made once and a run can take minutes (story descriptions call the
            # LLM); skip an article that got a story meanwhile, e.g. by an editor.
            if _has_story(article.id):
                continue
            _process_article(article, lookback)


def _process_article(article: Article, lookback: datetime) -> None:
    embedding_bytes = _normalize_embedding(article.embedding)

    # KNN query against normalized embeddings, scoped to lookback window
    rows = db.session.execute(
        db.text("""
            SELECT ae.article_id, ae.distance
            FROM article_embeddings_norm ae
            JOIN articles a ON a.id = ae.article_id
            WHERE ae.embedding MATCH :emb
              AND ae.article_id != :aid
              AND a.created_at >= :since
              AND k = 20
            ORDER BY ae.distance
        """),
        {"emb": embedding_bytes, "aid": article.id, "since": lookback},
    ).fetchall()

    if not rows:
        _create_new_story(article)
        return

    # Convert distances to similarities and find the best-matching story
    story_scores: dict[int, list[float]] = {}
    for row in rows:
        sim = _cosine_to_similarity(row.distance)
        neighbor = Article.query.get(row.article_id)
        if not neighbor:
            continue
        for story in neighbor.stories:
            if story.status not in ("active", "suggested"):
                continue
            story_scores.setdefault(story.id, []).append(sim)

    if not story_scores:
        _create_new_story(article)
        return

    # Pick the story with the highest average similarity
    best_story_id = max(story_scores, key=lambda sid: sum(story_scores[sid]) / len(story_scores[sid]))
    best_score = sum(story_scores[best_story_id]) / len(story_scores[best_story_id])
    best_story = Story.query.get(best_story_id)

    if best_score >= Config.STORY_AUTOMERGE_THRESHOLD:
        _auto_merge(article, best_story, best_score)
    elif best_score >= Config.STORY_SUGGEST_THRESHOLD:
        _suggest_merge(article, best_story, best_score)
    else:
        _create_new_story(article)


def _auto_merge(article: Article, story: Story, score: float) -> None:
    article.stories.append(story)
    story.updated_at = datetime.now(timezone.utc)
    log = StoryMergeLog(
        article_id=article.id,
        story_id=story.id,
        similarity_score=score,
        action="auto_merged",
        outcome="merged",
        resolved_by="system",
        resolved_at=datetime.now(timezone.utc),
    )
    db.session.add(log)
    db.session.commit()
    logger.info("Auto-merged article %d into story %d (score %.3f)", article.id, story.id, score)

    # Generate/refresh story description when story reaches 2+ summarized articles
    summarized = [a for a in story.articles if a.summary]
    if len(summarized) >= 2:
        generate_story_description(story)


def _suggest_merge(article: Article, story: Story, score: float) -> None:
    # Only create one pending suggestion per article-story pair
    existing = StoryMergeLog.query.filter_by(
        article_id=article.id, story_id=story.id, outcome="pending"
    ).first()
    if existing:
        return
    log = StoryMergeLog(
        article_id=article.id,
        story_id=story.id,
        similarity_score=score,
        action="suggested",
        outcome="pending",
        resolved_by="system",
    )
    db.session.add(log)
    db.session.commit()
    logger.info("Suggested merge: article %d → story %d (score %.3f)", article.id, story.id, score)


def generate_story_description(story: Story) -> bool:
    """Generate/refresh Story.title and Story.description from member article summaries.

    Deduplicates articles by URL so the same story covered by 3 sources only
    contributes one text block. Requires at least 2 unique-URL summaries.
    Promotes story.status to 'active' on success.
    Returns True if description was written.
    """
    from .llm import describe_story, choose_writing_model

    seen_urls: set = set()
    summaries: list[str] = []
    for article in sorted(story.articles, key=lambda a: a.published_at or a.created_at or datetime.min):
        if not article.summary:
            continue
        if article.url in seen_urls:
            continue
        seen_urls.add(article.url)
        summaries.append(f"{article.title}\n\n{article.summary}")

    if len(summaries) < 2:
        return False

    model = choose_writing_model()
    if model and model != story.description_model:
        story.description_model = model
        db.session.commit()
    result = describe_story(summaries, model=model)
    if not result:
        return False

    title, description = result
    story.title = title
    story.description = description
    story.description_model = model
    story.status = "active"
    db.session.commit()
    logger.info("Story %d description generated (%d unique sources)", story.id, len(summaries))
    return True


def _create_new_story(article: Article) -> None:
    story = Story(
        title=article.title,
        status="suggested",  # requires editorial promotion before going public
    )
    db.session.add(story)
    db.session.flush()
    article.stories.append(story)
    db.session.commit()
    logger.debug("Created new story %d for article %d", story.id, article.id)


def _normalize_embedding(raw_bytes: bytes) -> bytes:
    """Return L2-normalized version of raw float32 embedding bytes."""
    import math
    n = len(raw_bytes) // 4
    floats = struct.unpack(f"{n}f", raw_bytes)
    norm = math.sqrt(sum(f * f for f in floats))
    if norm == 0:
        return raw_bytes
    normalized = tuple(f / norm for f in floats)
    return struct.pack(f"{n}f", *normalized)


def find_similar_articles(article: Article, limit: int = 10, exclude_ids: set = None):
    """Return [(Article, similarity_score), ...] ordered by descending similarity.

    Uses article_embeddings_norm (unit-normalized vectors) so distances are in
    [0, 2] and _cosine_to_similarity gives clean [0, 1] scores.
    Same-URL duplicates are excluded in SQL. Additional IDs (e.g. story siblings
    already shown elsewhere) can be passed via exclude_ids.
    Returns an empty list if the article has no embedding.
    """
    if not article.embedding:
        return []
    excluded = exclude_ids or set()
    embedding_bytes = _normalize_embedding(article.embedding)
    rows = db.session.execute(
        db.text("""
            SELECT ae.article_id, ae.distance
            FROM article_embeddings_norm ae
            JOIN articles a ON a.id = ae.article_id
            WHERE ae.embedding MATCH :emb
              AND ae.article_id != :aid
              AND a.url != :url
              AND a.summary IS NOT NULL
              AND k = 20
            ORDER BY ae.distance
        """),
        {"emb": embedding_bytes, "aid": article.id, "url": article.url},
    ).fetchall()

    result = []
    for row in rows:
        if row.article_id in excluded:
            continue
        neighbor = db.session.get(Article, row.article_id)
        if neighbor:
            result.append((neighbor, _cosine_to_similarity(row.distance)))
        if len(result) >= limit:
            break
    return sorted(result, key=lambda x: x[1], reverse=True)


def search_by_text(query: str, limit: int = 50):
    """Embed query and return [(Article, similarity_score), ...] sorted by descending similarity.

    Uses article_embeddings_norm. URL-deduplicates results so the same story
    from multiple sources only appears once (highest-scoring copy kept).
    """
    import struct
    from .embedder import embed_text

    arr = embed_text(query)
    if arr is None:
        return []

    packed = struct.pack(f"{len(arr)}f", *arr)
    rows = db.session.execute(
        db.text("""
            SELECT ae.article_id, ae.distance
            FROM article_embeddings_norm ae
            JOIN articles a ON a.id = ae.article_id
            WHERE ae.embedding MATCH :emb
              AND a.summary IS NOT NULL
              AND k = 70
            ORDER BY ae.distance
        """),
        {"emb": packed},
    ).fetchall()

    seen_urls: set = set()
    result = []
    for row in rows:
        neighbor = db.session.get(Article, row.article_id)
        if not neighbor:
            continue
        if neighbor.url in seen_urls:
            continue
        seen_urls.add(neighbor.url)
        result.append((neighbor, _cosine_to_similarity(row.distance)))
        if len(result) >= limit:
            break
    return result


def untie_article_from_story(article_id: int, story_id: int) -> bool:
    """Admin action: remove an article from a story and mark the log as untied."""
    article = Article.query.get(article_id)
    story = Story.query.get(story_id)
    if not article or not story:
        return False

    if story in article.stories:
        article.stories.remove(story)

    log = StoryMergeLog.query.filter_by(
        article_id=article_id, story_id=story_id
    ).order_by(StoryMergeLog.created_at.desc()).first()

    if log:
        log.outcome = "untied"
        log.resolved_by = "admin"
        log.resolved_at = datetime.now(timezone.utc)

    db.session.commit()
    return True
