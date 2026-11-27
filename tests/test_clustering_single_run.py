import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask

from app.extensions import db
from app.models import Article, Source, Story
from app.services import clustering


class SingleRun(unittest.TestCase):
    """Two clustering runs at once used to give one article two stories (2026-11-27)."""

    def setUp(self):
        self.addCleanup(patch.stopall)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch.object(clustering, '_lock_path', return_value=Path(tmp.name) / 'clustering.lock').start()
        self.app = Flask(__name__)
        self.app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + str(Path(tmp.name) / 'db.sqlite')
        self.app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
        db.init_app(self.app)
        with self.app.app_context():
            db.create_all()
            source = Source(name='s', base_url='https://example.org/feed', type='rss')
            db.session.add(source)
            db.session.flush()
            for i in range(3):
                db.session.add(Article(source_id=source.id, url=f'https://example.org/{i}',
                                       title=f'a{i}', hash=f'h{i}', embedding=b'\0\0\x80?'))
            db.session.commit()
            self.ids = [a.id for a in Article.query.order_by(Article.id)]

    def stories_per_article(self):
        with self.app.app_context():
            return {a.id: len(a.stories) for a in Article.query}

    def test_second_run_skips_while_first_holds_the_lock(self):
        started, release = threading.Event(), threading.Event()
        calls = []

        def slow(article, lookback):
            calls.append(article.id)
            started.set()
            release.wait(5)
            clustering._create_new_story(article)

        with patch.object(clustering, '_process_article', side_effect=slow):
            first = threading.Thread(target=clustering.cluster_new_articles, args=(self.app,))
            first.start()
            self.assertTrue(started.wait(5))
            clustering.cluster_new_articles(self.app)   # returns at once: lock is held
            release.set()
            first.join(5)
        self.assertEqual(sorted(calls), self.ids)
        self.assertEqual(set(self.stories_per_article().values()), {1})

    def test_lock_is_released_after_a_failed_run(self):
        with patch.object(clustering, '_process_article', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                clustering.cluster_new_articles(self.app)
        with patch.object(clustering, '_process_article',
                          side_effect=lambda a, lb: clustering._create_new_story(a)):
            clustering.cluster_new_articles(self.app)
        self.assertEqual(set(self.stories_per_article().values()), {1})

    def test_article_that_got_a_story_meanwhile_is_skipped(self):
        def first_assigns_the_next(article, lookback):
            clustering._create_new_story(article)
            if article.id == self.ids[0]:
                clustering._create_new_story(db.session.get(Article, self.ids[1]))

        with patch.object(clustering, '_process_article', side_effect=first_assigns_the_next):
            clustering.cluster_new_articles(self.app)
        self.assertEqual(set(self.stories_per_article().values()), {1})
