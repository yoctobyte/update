import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from flask import Flask
from sqlalchemy import create_engine, inspect, text
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app.config import Config
from app.extensions import db
from app.models import Article, Source, Story
from app.services import llm, extractor, clustering


class TrialHarness(unittest.TestCase):
    def setUp(self):
        for key, value in {'LLM_BASE_URL': 'http://local/v1', 'LLM_AB_ENABLED': True,
                           'LLM_NANO_MODEL': 'jan', 'LLM_MODEL': 'legacy', 'TOWN': 'wageningen'}.items():
            self.addCleanup(patch.stopall)
            patch.object(Config, key, value).start()
        patch.object(llm, '_load_choice', None).start()
        self.client = Mock()
        patch.object(llm, '_get_client', return_value=self.client).start()
        patch.object(llm, '_get_cloud_client', return_value=self.client).start()
        patch.object(Config, 'LLM_CLOUD_MODEL', '').start()
        self.client.chat.completions.create.side_effect = self.respond
        self.content = json.dumps({'title': 'Een kop', 'summary': 'Een korte tekst.',
                                  'geo_scope': 'local', 'topics': []})

    def respond(self, **kwargs):
        return SimpleNamespace(model=kwargs['model'], choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))])


class Trial(TrialHarness):
    def test_nano_tasks_always_jan_despite_global_legacy_override(self):
        self.content = '{"worthy": true}'
        self.assertTrue(llm.evaluate_frontpage_worthy('Kop', '✧ Samenvatting'))
        args = self.client.chat.completions.create.call_args.kwargs
        self.assertEqual(args['model'], 'jan')
        self.assertNotIn('✧', args['messages'][0]['content'])

    def test_writing_both_models_get_correct_marker_once(self):
        for model, marker in llm.SUMMARY_MARKERS.items():
            result = llm.rewrite_article('Kop', 'Bron', {'town': 'Wageningen'}, model=model)
            self.assertEqual(result[1], marker + ' Een korte tekst.')
            self.assertEqual(self.client.chat.completions.create.call_args.kwargs['model'], model)
            self.assertEqual(llm.mark_summary(result[1], model), result[1])

    def test_story_summary_and_description(self):
        self.content = 'Een samenvatting.'
        self.assertEqual(llm.summarize_story(['✧ Eerste bron', '✦ Tweede bron'], model='jan'), '✦ Een samenvatting.')
        self.assertNotIn('✧', self.client.chat.completions.create.call_args.kwargs['messages'][0]['content'])
        self.content = '{"title":"Kop","description":"Tekst"}'
        self.assertEqual(llm.describe_story(['A', 'B'], model='qwen'), ('Kop', '✧ Tekst'))

    def load(self, backlog, idle):
        llm._load_choice = None
        patch.object(llm, '_writing_backlog', return_value=backlog).start()
        return patch.object(llm, '_homeai_idle', return_value=idle).start()

    def test_backlog_means_jan_without_asking_homeai(self):
        idle = self.load(Config.LLM_QWEN_MAX_BACKLOG + 1, True)
        self.assertEqual(llm.choose_writing_model(), 'jan')
        idle.assert_not_called()

    def test_caught_up_uses_qwen_only_when_homeai_idle(self):
        self.load(Config.LLM_QWEN_MAX_BACKLOG, False)
        self.assertEqual(llm.choose_writing_model(), 'jan')
        self.load(0, True)
        self.assertEqual(llm.choose_writing_model(), 'qwen')

    def test_explicit_model_is_kept(self):
        self.load(10_000, False)
        self.assertEqual(llm.choose_writing_model('qwen'), 'qwen')

    def test_choice_is_cached_briefly(self):
        idle = self.load(0, True)
        self.assertEqual(llm.choose_writing_model(), 'qwen')
        self.assertEqual(llm.choose_writing_model(), 'qwen')
        self.assertEqual(idle.call_count, 1)
        with patch.object(Config, 'LLM_LOAD_CHECK_SECONDS', 0):
            idle.return_value = False
            self.assertEqual(llm.choose_writing_model(), 'jan')

    def test_homeai_queue_parsing(self):
        quiet = {'gpu': {'llm_waiting': 0, 'drawing': None, 'gpu_reservation': None,
                         'draining': False, 'llm_errors': {}, 'llm_in_flight': 1}, 'jobs': []}
        busy = [{'jobs': [{'job_id': 'x'}]}, {'gpu': {'llm_waiting': 2}},
                {'gpu': {'drawing': 'flux2-klein'}}, {'gpu': {'gpu_reservation': {'owner': 'dubaai'}}},
                {'gpu': {'draining': True}}, {'gpu': {'llm_errors': {'qwen': 'oom'}}}]
        def answer(doc):
            resp = Mock()
            resp.__enter__ = Mock(return_value=resp)
            resp.__exit__ = Mock(return_value=False)
            resp.read = Mock(return_value=json.dumps(doc).encode())
            return resp
        with patch.object(Config, '_read_llm_key', return_value='k'), \
                patch.object(llm.urllib.request, 'urlopen') as urlopen:
            urlopen.return_value = answer(quiet)
            self.assertTrue(llm._homeai_idle())
            self.assertEqual(urlopen.call_args.args[0].full_url, 'http://local/queue')
            for change in busy:
                doc = {'gpu': {**quiet['gpu'], **change.get('gpu', {})}, 'jobs': change.get('jobs', [])}
                urlopen.return_value = answer(doc)
                self.assertFalse(llm._homeai_idle(), change)
            urlopen.side_effect = OSError('refused')
            self.assertFalse(llm._homeai_idle())

    def test_other_towns_and_cloud_are_not_in_trial(self):
        for field, value in [('TOWN', 'another-town'), ('LLM_BASE_URL', '')]:
            with patch.object(Config, field, value):
                self.assertFalse(llm.writing_trial_enabled())
                self.assertIsNone(llm.choose_writing_model())
                result = llm.rewrite_article('Kop', 'Bron', {})
                self.assertEqual(result[1], 'Een korte tekst.')

    def test_attribution_mismatch_is_failure_not_wrong_decoration(self):
        self.client.chat.completions.create.side_effect = None
        self.client.chat.completions.create.return_value = SimpleNamespace(model='qwen', choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))])
        with patch.object(llm.time, 'sleep'):
            self.assertIsNone(llm.rewrite_article('Kop', 'Bron', {}, model='jan'))
        models = [call.kwargs['model'] for call in self.client.chat.completions.create.call_args_list]
        self.assertEqual(models, ['jan', 'jan', 'jan'])


class Persistence(TrialHarness):
    def setUp(self):
        super().setUp()
        self.app = Flask(__name__)
        self.app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite://'
        self.app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
        db.init_app(self.app)
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.source = Source(name='Test', base_url='https://example.test', type='rss', trusted_local=True)
        db.session.add(self.source)
        db.session.commit()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def article(self, number):
        article = Article(source_id=self.source.id, url=f'https://example.test/{number}',
                          title='Kop', extracted_text='Bron ' * 30, hash=f'{number:064x}')
        db.session.add(article)
        db.session.commit()
        return article

    def test_model_is_stored_before_the_call_and_a_retry_rechooses_by_load(self):
        article = self.article(1)
        choices = iter(['qwen', 'jan'])
        with patch.object(llm, 'load_based_writing_model', side_effect=lambda: next(choices)), \
                patch.object(Config, 'geo_context', return_value={}), \
                patch.object(extractor, 'rewrite_article', side_effect=[None, ('Kop', '✦ Tekst', 'local', [])]) as rewrite:
            self.assertFalse(extractor.extract_article(article))
            db.session.expire_all()
            self.assertEqual(db.session.get(Article, article.id).summary_model, 'qwen')
            self.assertTrue(extractor.extract_article(article))
            self.assertEqual([c.kwargs['model'] for c in rewrite.call_args_list], ['qwen', 'jan'])
            self.assertEqual((article.summary, article.summary_model), ('✦ Tekst', 'jan'))

    def test_real_backlog_count_ignores_done_and_skipped(self):
        done, skipped, pending = self.article(1), self.article(2), self.article(3)
        done.summary, skipped.skip_extraction = 'Klaar', True
        db.session.commit()
        self.assertEqual(llm._writing_backlog(), 1)

    def test_batch_keeps_newest_first_order(self):
        for i in range(1, 5):
            self.article(i)
        order = []
        with patch.object(extractor, 'llm_reachable', return_value=True), \
                patch.object(extractor, 'extract_article', side_effect=lambda a: order.append(a.id) or False):
            extractor.extract_all_pending(self.app)
        self.assertEqual(order, [4, 3, 2, 1])

    def test_story_records_model_and_rechooses_on_retry(self):
        a, b = self.article(1), self.article(2)
        a.summary, b.summary = '✦ A', '✧ B'
        story = Story(title='Verhaal', articles=[a, b])
        db.session.add(story)
        db.session.commit()
        choices = iter(['qwen', 'jan'])
        with patch.object(llm, 'load_based_writing_model', side_effect=lambda: next(choices)), \
                patch.object(llm, 'describe_story', side_effect=[None, ('Titel', '✦ Tekst')]) as write:
            self.assertFalse(clustering.generate_story_description(story))
            self.assertEqual(story.description_model, 'qwen')
            self.assertTrue(clustering.generate_story_description(story))
            self.assertEqual((story.description, story.description_model), ('✦ Tekst', 'jan'))
            self.assertEqual([c.kwargs['model'] for c in write.call_args_list], ['qwen', 'jan'])


class Migration(unittest.TestCase):
    def test_additive_upgrade_preserves_existing_rows_and_has_no_backfill(self):
        path = Path(__file__).resolve().parents[1] / 'migrations/versions/0024_writing_trial.py'
        spec = importlib.util.spec_from_file_location('writing_migration', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        engine = create_engine('sqlite://')
        with engine.begin() as conn:
            conn.execute(text('CREATE TABLE articles (id INTEGER PRIMARY KEY, summary TEXT)'))
            conn.execute(text('CREATE TABLE stories (id INTEGER PRIMARY KEY, description TEXT)'))
            conn.execute(text("INSERT INTO articles VALUES (1, 'Old summary')"))
            with Operations.context(MigrationContext.configure(conn)):
                migration.upgrade()
            self.assertEqual(conn.execute(text('SELECT summary, summary_model FROM articles')).one(), ('Old summary', None))
            self.assertIn('description_model', {c['name'] for c in inspect(conn).get_columns('stories')})
            with Operations.context(MigrationContext.configure(conn)):
                migration.downgrade()
            self.assertEqual(conn.execute(text('SELECT summary FROM articles')).scalar(), 'Old summary')
