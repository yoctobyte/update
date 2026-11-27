import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask

from app.extensions import db
from app.models import Article, Source
from app.services import extractor


class ParallelBatch(unittest.TestCase):
    """EXTRACT_WORKERS > 1: several LLM workers behind the bridge are used at once (2026-11-27)."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = Flask(__name__)
        self.app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///' + str(Path(tmp.name) / 'db.sqlite')
        self.app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
        db.init_app(self.app)
        with self.app.app_context():
            db.create_all()
            src = Source(name='Feed', base_url='https://feed.test', type='rss')
            db.session.add(src)
            db.session.flush()
            for n in range(6):
                db.session.add(Article(source_id=src.id, url=f'https://feed.test/{n}', title=f'Kop {n}',
                                       extracted_text='tekst', hash=f'{n:064x}'))
            db.session.commit()
            self.articles = Article.query.order_by(Article.id).all()
            self.ids = [a.id for a in self.articles]
        self.addCleanup(self._drop)

    def _drop(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_each_article_once_and_really_in_parallel(self):
        seen, lock = [], threading.Lock()
        barrier = threading.Barrier(3, timeout=5)   # only passes if 3 run at the same time

        def fake(article):
            barrier.wait()
            with lock:
                seen.append(article.id)
            article.summary = 'ok'
            db.session.commit()
            return True

        with patch.object(extractor, 'extract_article', side_effect=fake):
            done = extractor._extract_batch(self.app, self.articles, 3)
        self.assertEqual(done, 6)
        self.assertEqual(sorted(seen), self.ids)
        with self.app.app_context():
            self.assertEqual(Article.query.filter(Article.summary.is_(None)).count(), 0)

    def test_outage_stops_new_starts_and_is_raised(self):
        started = []

        def fake(article):
            started.append(article.id)
            raise extractor.LLMUnavailable('down')

        with patch.object(extractor, 'extract_article', side_effect=fake):
            with self.assertRaises(extractor.LLMUnavailable):
                extractor._extract_batch(self.app, self.articles, 2)
        self.assertLess(len(started), 6)

    def test_one_worker_is_the_old_sequential_loop(self):
        threads = set()

        def fake(article):
            threads.add(threading.get_ident())
            return True

        with patch.object(extractor, 'extract_article', side_effect=fake):
            self.assertEqual(extractor._extract_batch(self.app, self.articles, 1), 6)
        self.assertEqual(threads, {threading.get_ident()})
