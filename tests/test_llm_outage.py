import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from flask import Flask
from openai import APIConnectionError, APIStatusError

from app.config import Config
from app.extensions import db
from app.models import Article, Source
from app.services import extractor, llm

REQ = httpx.Request('POST', 'http://local/v1/chat/completions')


def status_error(code):
    return APIStatusError('x', response=httpx.Response(code, request=REQ), body=None)


class CallFlag(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.object(Config, 'LLM_BASE_URL', 'http://local/v1').start()
        patch.object(Config, 'LLM_AB_ENABLED', False).start()
        patch.object(llm.time, 'sleep').start()
        self.client = Mock()
        patch.object(llm, '_get_client', return_value=self.client).start()

    def call(self, error):
        self.client.chat.completions.create.side_effect = error
        self.assertIsNone(llm._call([{'role': 'user', 'content': 'x'}], model='jan'))
        return llm.last_call_unreachable()

    def test_server_outages_are_flagged(self):
        self.assertTrue(self.call(APIConnectionError(request=REQ)))
        self.assertTrue(self.call(status_error(503)))

    def test_request_failures_are_not(self):
        self.assertFalse(self.call(RuntimeError('bad model')))
        self.assertFalse(self.call(status_error(500)))

    def test_success_clears_the_flag(self):
        self.call(APIConnectionError(request=REQ))
        self.client.chat.completions.create.side_effect = None
        self.client.chat.completions.create.return_value = SimpleNamespace(
            model='jan', choices=[SimpleNamespace(message=SimpleNamespace(content='ok'))])
        self.assertEqual(llm._call([{'role': 'user', 'content': 'x'}], model='jan'), 'ok')
        self.assertFalse(llm.last_call_unreachable())


class Extraction(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        patch.object(Config, 'LLM_BASE_URL', 'http://local/v1').start()
        patch.object(Config, 'LLM_AB_ENABLED', False).start()
        patch.object(Config, 'geo_context', return_value={}).start()
        self.app = Flask(__name__)
        self.app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite://'
        self.app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
        db.init_app(self.app)
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.source = Source(name='Feed', base_url='https://feed.test', type='rss')
        db.session.add(self.source)
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def article(self, n):
        a = Article(source_id=self.source.id, url=f'https://feed.test/{n}', title=f'Kop {n}',
                    extracted_text=f'Tekst {n} ' * 10, hash=f'{n:064x}', extract_attempts=2)
        db.session.add(a)
        db.session.commit()
        return a

    def test_outage_refunds_the_attempt(self):
        a = self.article(1)
        with patch.object(extractor, 'rewrite_article', return_value=None), \
                patch.object(extractor, 'last_call_unreachable', return_value=True):
            with self.assertRaises(extractor.LLMUnavailable):
                extractor.extract_article(a)
        db.session.expire_all()
        self.assertEqual(db.session.get(Article, a.id).extract_attempts, 2)

    def test_ordinary_failure_still_counts(self):
        a = self.article(1)
        with patch.object(extractor, 'rewrite_article', return_value=None), \
                patch.object(extractor, 'last_call_unreachable', return_value=False):
            self.assertFalse(extractor.extract_article(a))
        self.assertEqual(a.extract_attempts, 3)

    def test_batch_is_skipped_when_server_is_down(self):
        self.article(1)
        with patch.object(extractor, 'llm_reachable', return_value=False), \
                patch.object(extractor, 'extract_article') as extract:
            extractor.extract_all_pending(self.app)
        extract.assert_not_called()

    def test_batch_stops_at_the_first_outage(self):
        for n in (1, 2, 3):
            self.article(n)
        with patch.object(extractor, 'llm_reachable', return_value=True), \
                patch.object(extractor, 'rewrite_article', return_value=None) as rewrite, \
                patch.object(extractor, 'last_call_unreachable', return_value=True):
            extractor.extract_all_pending(self.app)
        self.assertEqual(rewrite.call_count, 1)
        self.assertEqual([a.extract_attempts for a in Article.query.all()], [2, 2, 2])


if __name__ == '__main__':
    unittest.main()
