import unittest
from unittest.mock import patch

from flask import Flask

from app.config import Config
from app.extensions import db
from app.models import Article, Source, Topic
from app.services import extractor, llm


class Dedupe(unittest.TestCase):
    def setUp(self):
        self.addCleanup(patch.stopall)
        for key, value in {'LLM_BASE_URL': 'http://local/v1', 'LLM_AB_ENABLED': True,
                           'TOWN': 'wageningen'}.items():
            patch.object(Config, key, value).start()
        patch.object(llm, 'load_based_writing_model', return_value='jan').start()
        patch.object(Config, 'geo_context', return_value={}).start()
        patch.object(extractor, '_verify_geo_scope', side_effect=lambda g, *a: g).start()
        self.rewrite = patch.object(extractor, 'rewrite_article',
                                    return_value=('Nieuwe kop', '✦ Tekst', 'national', ['Politiek'])).start()
        self.app = Flask(__name__)
        self.app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite://'
        self.app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
        db.init_app(self.app)
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.topic = Topic(name='Politiek')
        self.feed_a = Source(name='NRC Nieuws', base_url='https://nrc.test/a', type='rss')
        self.feed_b = Source(name='NRC Snel', base_url='https://nrc.test/b', type='rss')
        self.local = Source(name='Lokaal', base_url='https://lokaal.test', type='rss', trusted_local=True)
        db.session.add_all([self.topic, self.feed_a, self.feed_b, self.local])
        db.session.commit()
        self.n = 0

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def article(self, source, title='Kop', text='Dezelfde tekst ' * 10):
        self.n += 1
        a = Article(source_id=source.id, url=f'https://nrc.test/{self.n}', title=title,
                    extracted_text=text, hash=f'{self.n:064x}')
        db.session.add(a)
        db.session.commit()
        return a

    def test_identical_input_reuses_the_summary_without_an_llm_call(self):
        first, second = self.article(self.feed_a), self.article(self.feed_b, text='Dezelfde  tekst ' * 10)
        self.assertTrue(extractor.extract_article(first))
        self.assertTrue(extractor.extract_article(second))
        self.assertEqual(self.rewrite.call_count, 1)
        self.assertEqual((second.title, second.summary, second.summary_model, second.geo_scope),
                         ('Nieuwe kop', '✦ Tekst', 'jan', 'national'))
        self.assertEqual(second.topics, [self.topic])
        self.assertEqual(second.extract_attempts, 0)

    def test_different_title_or_text_is_not_a_duplicate(self):
        base = self.article(self.feed_a)
        extractor.extract_article(base)
        for other in (self.article(self.feed_b, title='Andere kop'),
                      self.article(self.feed_b, text='Andere tekst ' * 10)):
            extractor.extract_article(other)
        self.assertEqual(self.rewrite.call_count, 3)

    def test_failed_first_copy_is_no_donor_and_hash_is_stored_before_the_call(self):
        self.rewrite.return_value = None
        first = self.article(self.feed_a)
        self.assertFalse(extractor.extract_article(first))
        db.session.expire_all()
        self.assertEqual(db.session.get(Article, first.id).input_hash,
                         extractor.input_hash('Kop', 'Dezelfde tekst ' * 10))
        self.rewrite.return_value = ('Nieuwe kop', '✦ Tekst', 'national', [])
        self.assertTrue(extractor.extract_article(self.article(self.feed_b)))
        self.assertEqual(self.rewrite.call_count, 2)

    def test_trusted_local_donor_does_not_give_its_forced_local_scope_away(self):
        extractor.extract_article(self.article(self.local))
        national = self.article(self.feed_a)
        extractor.extract_article(national)
        self.assertEqual(self.rewrite.call_count, 2)
        self.assertEqual(national.geo_scope, 'national')

    def test_trusted_local_recipient_takes_a_donor_but_stays_local(self):
        extractor.extract_article(self.article(self.feed_a))
        local = self.article(self.local)
        self.assertTrue(extractor.extract_article(local))
        self.assertEqual(self.rewrite.call_count, 1)
        self.assertEqual(local.geo_scope, 'local')


if __name__ == '__main__':
    unittest.main()
