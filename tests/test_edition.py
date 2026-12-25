"""Independent newspaper routes, multi-label Jan sorting, migration and legacy isolation."""
import fcntl
import importlib.util
import json
import os
import re
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from flask import Flask
from sqlalchemy import create_engine, text, inspect
from alembic.migration import MigrationContext
from alembic.operations import Operations

from app import create_app
from app.config import Config
from app.extensions import db
from app.models import Article, Source, ArticleCategory, EditorialClassification, Topic, Story, EditionTopic
from app.services import editorial, frontpage, llm


class DatabaseHarness(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        for key, value in {'DATA_ROOT': Path(self.temp.name), 'TOWN': 'wageningen',
                           'LLM_BASE_URL': 'http://local/v1', 'LLM_AB_ENABLED': True}.items():
            patch.object(Config, key, value).start()
        patch.dict(os.environ, {'TESTING': '1', 'SCHEDULER': 'off',
                                'FLASK_SECRET_KEY': 'test-only-edition-secret-key'}).start()
        self.addCleanup(patch.stopall)
        self.app = create_app('wageningen')
        self.app.config['TESTING'] = True
        self.ctx = self.app.app_context()
        self.ctx.push()
        db.create_all()
        self.source = Source(name='Een bron', base_url='https://example.test', type='rss', active=True)
        db.session.add(self.source)
        db.session.commit()
        self.client = self.app.test_client()

    def tearDown(self):
        db.session.remove()
        db.engine.dispose()
        self.ctx.pop()

    def article(self, number, categories=(), geo='national', title=None, url=None):
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        a = Article(id=number, source_id=self.source.id, title=title or f'Nieuwsbericht {number}',
                    url=url or f'https://example.test/{number}', summary='✦ Een kort nieuwsbericht.',
                    summary_model='jan', hash=f'{number:064x}', geo_scope=geo,
                    created_at=now, published_at=now - timedelta(minutes=number))
        a.edition_categories = [ArticleCategory(category=c) for c in categories]
        db.session.add(a)
        db.session.commit()
        return a


class EditionRoutes(DatabaseHarness):
    def setUp(self):
        super().setUp()
        self.local = self.article(1, ['cultuur'], geo='local')
        self.multi = self.article(2, ['politiek', 'economie'])
        self.sport = self.article(3, ['sport'], geo='intl')
        self.article(4, ['sport'], geo='intl', url=self.sport.url)

    def test_new_routes_share_isolated_css_and_remain_unlisted(self):
        with patch.object(llm, '_call', side_effect=AssertionError('page must not call an LLM')):
            for slug in ['frontpage'] + list(editorial.RUBRIC_NAMES):
                response = self.client.get('/' + slug)
                self.assertEqual(response.status_code, 200, slug)
                self.assertEqual(response.headers['X-Robots-Tag'], 'noindex, nofollow')
                body = response.get_data(as_text=True)
                self.assertIn('css/edition.css', body)
                self.assertNotIn('css/main.css', body)
                self.assertIn('data-layout="editorial"', body)
                self.assertNotIn('js/site.js', body)
            legacy = self.client.get('/').get_data(as_text=True)
            self.assertIn('css/main.css', legacy)
            self.assertNotIn('css/edition.css', legacy)
            self.assertNotIn('href="/frontpage', legacy)
            self.assertNotIn('href="/sport', legacy)

    def test_multi_category_membership_and_independent_area_filter(self):
        for section in ('politiek', 'economie'):
            body = self.client.get('/' + section).get_data(as_text=True)
            self.assertIn('data-article-id="2"', body)
        body = self.client.get('/politiek?gebied=wereld').get_data(as_text=True)
        self.assertNotIn('data-article-id="2"', body)
        body = self.client.get('/cultuur?gebied=lokaal').get_data(as_text=True)
        self.assertIn('data-article-id="1"', body)
        body = self.client.get('/sport?gebied=nederland').get_data(as_text=True)
        self.assertNotIn('data-article-id="3"', body)

    def test_war_and_geopolitics_are_independent_with_optional_overlap(self):
        self.article(10, ['oorlog'], geo='intl', title='Aanval tijdens gewapend conflict')
        self.article(11, ['geopolitiek'], geo='intl', title='Diplomatieke top over bondgenootschappen')
        self.article(12, ['oorlog', 'geopolitiek'], geo='intl', title='Onderhandelingen over een wapenstilstand')
        war = self.client.get('/oorlog').get_data(as_text=True)
        geopolitical = self.client.get('/geopolitiek').get_data(as_text=True)
        self.assertIn('data-article-id="10"', war)
        self.assertNotIn('data-article-id="11"', war)
        self.assertIn('data-article-id="11"', geopolitical)
        self.assertNotIn('data-article-id="10"', geopolitical)
        for body in (war, geopolitical):
            self.assertIn('data-article-id="12"', body)
            self.assertIn('css/edition.css', body)
        legacy = self.client.get('/').get_data(as_text=True)
        self.assertNotIn('href="/oorlog', legacy)
        self.assertNotIn('href="/geopolitiek', legacy)

    def test_deduplicates_url_and_active_story_siblings(self):
        self.assertEqual([a.id for a in editorial.recent_articles(category='sport')], [3])
        story = Story(title='Een verhaal', status='active', articles=[self.local, self.multi])
        db.session.add(story)
        db.session.commit()
        feed = editorial.recent_articles()
        self.assertEqual(len([a for a in feed if a.id in (1, 2)]), 1)

    def test_article_keeps_new_shell_and_markers_and_escapes_title(self):
        self.multi.title = '<script>alert(1)</script>'
        db.session.commit()
        response = self.client.get('/frontpage/nieuws/2/een-kop')
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn('css/edition.css', body)
        self.assertIn('✦ Een kort nieuwsbericht.', body)
        self.assertIn('&lt;script&gt;', body)
        self.assertNotIn('<script>alert(1)</script>', body)
        self.assertNotIn('href="/nieuws/', body)
        self.assertIn('href="/regio"', body)

    def test_normal_summaries_stay_full_and_only_long_text_has_expansion(self):
        normal = self.article(30, ['cultuur'], title='Gewone samenvatting')
        normal.summary = 'woord ' * 150 + 'Dit is de laatste zin.'
        long = self.article(31, ['cultuur'], title='Lange samenvatting')
        long.summary = 'lang ' * 300 + 'Ook deze slotzin blijft beschikbaar.'
        db.session.commit()
        body = self.client.get('/cultuur').get_data(as_text=True)
        self.assertIn(normal.summary, body)
        self.assertIn(long.summary, body)
        self.assertEqual(body.count('<details class="edition-summary">'), 1)
        self.assertIn('Lees volledige samenvatting', body)
        self.assertIn('Inklappen', body)

    def test_invalid_filters_and_write_methods_do_not_mutate(self):
        for path in ('/sport?gebied=unknown', '/sport?pagina=abc'):
            self.assertEqual(self.client.get(path).status_code, 400)
        for path in ('/sport?pagina=0', '/sport?pagina=1000', '/frontpage/nieuws/999/nope'):
            self.assertEqual(self.client.get(path).status_code, 404)
        self.assertEqual(self.client.post('/frontpage').status_code, 405)
        self.assertEqual(ArticleCategory.query.count(), 5)
        self.assertEqual(Topic.query.count(), 0)

    def test_balanced_frontpage_has_no_duplicates_and_represents_topics(self):
        feed = editorial.recent_articles()
        ranked = editorial.balanced_frontpage(feed)
        self.assertEqual(len({a.id for a in ranked}), len(ranked))
        self.assertEqual({c.category for a in ranked for c in a.edition_categories}, {'cultuur', 'politiek', 'economie', 'sport'})


class HomePageChoice(DatabaseHarness):
    """The new edition as "/", and the way back to the classic layout."""
    def setUp(self):
        super().setUp()
        self.item = self.article(1, ['cultuur'], geo='local')

    def get(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, path)
        return response, response.get_data(as_text=True)

    def test_before_going_live_only_the_classic_address_links_to_the_edition(self):
        _, home = self.get('/')
        self.assertNotIn('Nieuwe weergave', home)
        response, classic = self.get('/klassiek')
        self.assertIn('css/main.css', classic)
        self.assertIn('href="/frontpage"', classic)
        self.assertIn('noindex', response.headers['X-Robots-Tag'])
        self.assertNotIn('data-classic-home', self.get('/frontpage')[1])

    def test_edition_as_home_is_listed_and_keeps_the_previous_view_as_classic(self):
        frontpage.set_homepage_view('week')
        frontpage.set_homepage_view('editie')
        frontpage.set_homepage_view('editie')  # saving twice must not lose the classic view
        self.assertEqual(frontpage.get_classic_view(), 'week')
        response, home = self.get('/')
        self.assertIn('css/edition.css', home)
        self.assertIn('data-classic-home="/klassiek"', home)
        self.assertIn('data-weergave="klassiek"', home)
        self.assertNotIn('noindex', home)
        self.assertNotIn('X-Robots-Tag', response.headers)
        self.assertNotIn('Set-Cookie', response.headers)
        self.assertNotIn('X-Robots-Tag', self.get('/cultuur')[0].headers)
        self.assertIn('content="noindex, follow"', self.get('/cultuur?gebied=lokaal')[1])
        self.assertRegex(self.get('/frontpage')[1], r'rel="canonical" href="[^"]+//[^/"]+/"')
        self.assertIn('/cultuur</loc>', self.get('/sitemap.xml')[1])
        _, classic = self.get('/klassiek')
        self.assertIn('css/main.css', classic)
        self.assertIn('data-weergave="nieuw"', classic)
        frontpage.set_homepage_view('lokaal')
        self.assertIn('css/main.css', self.get('/')[1])
        self.assertNotIn('/cultuur</loc>', self.get('/sitemap.xml')[1])

    def test_article_points_to_its_classic_address_and_footer_links_work(self):
        _, body = self.get('/frontpage/nieuws/1/nieuwsbericht-1')
        self.assertRegex(body, r'rel="canonical" href="[^"]+/nieuws/1/nieuwsbericht-1"')
        self.assertNotRegex(body, r'rel="canonical" href="[^"]+/frontpage/')
        footer = body[body.index('edition-footer-links'):]
        links = re.findall(r'href="(/[^"]*)"', footer)
        for path in ('/verzoek-verwijdering', '/privacy', '/zoeken', '/agenda', '/ingezonden', '/over-ons'):
            self.assertIn(path, links)
        for path in links:
            self.get(path)


class TopOfThePage(DatabaseHarness):
    def test_weightier_story_leads_instead_of_the_newest(self):
        self.article(1, ['sport'], geo='intl')
        self.article(200, ['politiek'], geo='local')
        self.assertEqual(editorial.balanced_frontpage(editorial.recent_articles())[0].id, 200)

    def test_old_local_story_does_not_lead(self):
        old = self.article(2, ['politiek'], geo='local')
        old.published_at = old.created_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(days=5)
        db.session.commit()
        self.article(1, ['sport'], geo='national')
        self.assertEqual(editorial.balanced_frontpage(editorial.recent_articles())[0].id, 1)

    def test_wageningen_is_among_the_first_four(self):
        national = [self.article(n, ['politiek'], geo='national') for n in range(1, 30)]
        local = self.article(2000, ['sport'], geo='local')  # 33 hours old
        others = [Source(name=f'Bron {n}', base_url=f'https://b{n}.test', type='rss', active=True) for n in range(5)]
        db.session.add_all(others)
        db.session.commit()
        for article, source in zip(national[:5], others):
            article.source_id = source.id
        db.session.add(Story(title='Groot nieuws', status='active', articles=national[:5]))
        db.session.commit()
        feed = editorial.recent_articles()
        self.assertEqual(feed[0].coverage, 5)
        first = [a.id for a in editorial.balanced_frontpage(feed)[:4]]
        self.assertEqual(first[0], national[0].id)
        self.assertIn(local.id, first)

    def test_columns_hold_every_story_once_for_any_number(self):
        items = [self.article(n, ['cultuur']) for n in range(1, 13)]
        for index, article in enumerate(items):
            article.summary = 'woord ' * (30 + 40 * (index % 4))
        for count in range(0, 13):
            under, beside, rest = editorial.split_top(items[:count])
            self.assertEqual(sorted(a.id for a in under + beside + rest), [a.id for a in items[1:count]])


class Sorting(DatabaseHarness):
    def test_batch_validation_retains_multiple_labels_but_rejects_unknown_labels(self):
        raw = '{"1":{"onderwerp":"woningbouwbeleid","rubrieken":["politiek","economie"]},"2":{"onderwerp":"test","rubrieken":["fake"]},"3":{"onderwerp":"test","rubrieken":[]},"999":{"onderwerp":"sport","rubrieken":["sport"]}}'
        with patch.object(llm, '_call', return_value=raw) as call:
            result = editorial.classify_batch([dict(id=i, title='Kop', summary='Tekst') for i in (900001, 900002, 900003)])
        self.assertEqual(result, {900001: {'categories': ['politiek', 'economie'], 'topics': []}, 900003: {'categories': ['overig'], 'topics': []}})
        self.assertEqual(call.call_args.kwargs['task'], 'categorization')

    def test_classifier_accepts_separate_war_and_geopolitics_labels(self):
        raw = json.dumps({'1': {'onderwerp': 'militaire aanval', 'rubrieken': ['oorlog']},
                          '2': {'onderwerp': 'diplomatie', 'rubrieken': ['geopolitiek']},
                          '3': {'onderwerp': 'vredesonderhandelingen', 'rubrieken': ['oorlog', 'geopolitiek']}})
        with patch.object(llm, '_call', return_value=raw):
            result = editorial.classify_batch([dict(id=i, title='Kop', summary='Tekst') for i in (20, 21, 22)])
        self.assertEqual(result, {20: {'categories':['oorlog'], 'topics':[]}, 21: {'categories':['geopolitiek'], 'topics':[]}, 22: {'categories':['oorlog','geopolitiek'], 'topics':[]}})

    def test_sorting_still_uses_jan_with_writing_trial_disabled(self):
        client = Mock()
        client.chat.completions.create.return_value = SimpleNamespace(model='jan', choices=[SimpleNamespace(message=SimpleNamespace(content='{"1":{"onderwerp":"onderzoek","rubrieken":["wetenschap"]}}'))])
        with patch.object(Config, 'LLM_AB_ENABLED', False), patch.object(Config, 'LLM_MODEL', 'qwen'), patch.object(llm, '_get_client', return_value=client):
            self.assertEqual(editorial.classify_batch([dict(id=1, title='Kop', summary='Tekst')]), {1: {'categories': ['wetenschap'], 'topics': []}})
        self.assertEqual(client.chat.completions.create.call_args.kwargs['model'], 'jan')

    def test_attempts_committed_before_llm_and_results_do_not_touch_legacy(self):
        article = self.article(1)
        path = Config.DATA_ROOT / Config.TOWN / 'database.db'
        def classify(items, known_topics=()):
            with sqlite3.connect(path, timeout=.2) as conn:
                self.assertEqual(conn.execute('SELECT attempts FROM editorial_classifications WHERE article_id=1').fetchone()[0], 1)
                # No writer lock spans the model call.
                conn.execute('UPDATE editorial_classifications SET attempts=attempts WHERE article_id=1')
            return {1: {'categories': ['politiek', 'economie'], 'topics': ['Klimaattop']}}
        with patch.object(editorial, 'classify_batch', side_effect=classify):
            self.assertEqual(editorial.classify_pending(self.app), 1)
        db.session.refresh(article)
        self.assertEqual(article.summary, '✦ Een kort nieuwsbericht.')
        self.assertEqual(article.summary_model, 'jan')
        self.assertEqual(Topic.query.count(), 0)
        self.assertEqual({c.category for c in article.edition_categories}, {'politiek', 'economie'})
        with patch.object(editorial, 'classify_batch') as second:
            self.assertEqual(editorial.classify_pending(self.app), 0)
            second.assert_not_called()

    def test_new_classifier_keeps_old_labels_until_a_valid_atomic_replacement(self):
        article = self.article(1, ['wetenschap'])
        db.session.add(EditorialClassification(article_id=1, attempts=2,
            classified_at=datetime.now(timezone.utc).replace(tzinfo=None), model='jan'))
        db.session.commit()
        with patch.object(editorial, 'classify_batch', return_value={}):
            self.assertEqual(editorial.classify_pending(self.app), 0)
        state = db.session.get(EditorialClassification, 1)
        self.assertEqual(state.attempts, 1)
        self.assertEqual(state.model, editorial.CLASSIFIER_VERSION)
        self.assertEqual({c.category for c in article.edition_categories}, {'wetenschap'})
        with patch.object(editorial, 'classify_batch', return_value={1: {'categories': ['samenleving'], 'topics': []}}):
            self.assertEqual(editorial.classify_pending(self.app), 1)
        db.session.refresh(article)
        db.session.refresh(state)
        self.assertEqual({c.category for c in article.edition_categories}, {'samenleving'})
        self.assertIsNotNone(state.classified_at)
        self.assertEqual(article.summary, '✦ Een kort nieuwsbericht.')

    def test_failure_retries_bounded_and_shared_lock_prevents_duplicate_workers(self):
        self.article(1)
        with patch.object(editorial, 'classify_batch', return_value={}) as call:
            for _ in range(4):
                self.assertEqual(editorial.classify_pending(self.app), 0)
            self.assertEqual(call.call_count, 3)
        lock_path = Config.DATA_ROOT / Config.TOWN / '.editorial-classify.lock'
        with lock_path.open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with patch.object(editorial, 'classify_batch') as call:
                self.assertEqual(editorial.classify_pending(self.app), 0)
                call.assert_not_called()
        self.assertEqual(ArticleCategory.query.count(), 0)


class Migration(unittest.TestCase):
    def test_only_adds_small_tables_without_altering_old_article_data(self):
        path = Path(__file__).resolve().parents[1] / 'migrations/versions/0025_editorial_categories.py'
        spec = importlib.util.spec_from_file_location('edition_migration', path)
        migration = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(migration)
        engine = create_engine('sqlite://')
        with engine.begin() as conn:
            conn.execute(text('CREATE TABLE articles (id INTEGER PRIMARY KEY, summary TEXT)'))
            conn.execute(text("INSERT INTO articles VALUES (1, '✦ Old summary')"))
            before = conn.execute(text("SELECT sql FROM sqlite_master WHERE name='articles'")).scalar()
            with Operations.context(MigrationContext.configure(conn)):
                migration.upgrade()
            self.assertEqual(conn.execute(text("SELECT sql FROM sqlite_master WHERE name='articles'")).scalar(), before)
            self.assertEqual(conn.execute(text('SELECT summary FROM articles')).scalar(), '✦ Old summary')
            with Operations.context(MigrationContext.configure(conn)):
                migration.downgrade()
            self.assertEqual(inspect(conn).get_table_names(), ['articles'])


class Topics(DatabaseHarness):
    def test_overig_only_for_true_empty_and_never_alongside_a_real_category(self):
        raw = json.dumps({'1': {'onderwerp':'geen rubriek','rubrieken':[]},
                          '2': {'onderwerp':'politiek','rubrieken':['overig','politiek']},
                          '3': {'onderwerp':'onjuist','rubrieken':['not-a-category']}})
        with patch.object(llm,'_call',return_value=raw):
            result=editorial.classify_batch([dict(id=i,title='Kop',summary='Tekst') for i in (1,2,3)])
        self.assertEqual(result[1]['categories'],['overig'])
        self.assertEqual(result[2]['categories'],['politiek'])
        self.assertNotIn(3,result)

    def test_topic_normalization_reuses_summit_aliases_and_rejects_generic_or_unsafe(self):
        self.assertEqual(editorial.normalize_topic('COP31'),'Klimaattop')
        self.assertEqual(editorial.normalize_topic('Klimaatconferentie'),'Klimaattop')
        for invalid in ('politiek','actueel','overig','<script>','https://bad.test',123):
            self.assertIsNone(editorial.normalize_topic(invalid))
        raw=json.dumps({'1':{'onderwerp':'klimaattop','rubrieken':['geopolitiek'], 'actueel':['COP31','Klimaattop']}})
        with patch.object(llm,'_call',return_value=raw):
            result=editorial.classify_batch([dict(id=1,title='COP31',summary='Onderhandelingen')])
        self.assertEqual(result[1]['topics'],['Klimaattop'])

    def test_targeted_persistence_keeps_legacy_topics_and_writing_attribution(self):
        a=self.article(1,['politiek']);other=self.article(2,['sport'])
        answer={1:{'categories':['geopolitiek'],'topics':['Klimaattop']}}
        with patch.object(editorial,'classify_batch',return_value=answer):
            self.assertEqual(editorial.classify_pending(self.app,article_ids=[1]),1)
        db.session.refresh(a);db.session.refresh(other)
        self.assertEqual([t.label for t in a.edition_topics],['Klimaattop'])
        self.assertFalse(other.edition_topics)
        self.assertIsNone(db.session.get(EditorialClassification,2))
        self.assertEqual(a.summary_model,'jan')
        self.assertEqual(Topic.query.count(),0)

    def test_activity_needs_independent_coverage_deduplicates_urls_and_expires(self):
        topic=EditionTopic(label='Klimaattop',slug='klimaattop');db.session.add(topic)
        a=self.article(1,['geopolitiek'],url='https://one.test/bericht')
        b=self.article(2,['geopolitiek'],url='https://one.test/bericht?utm_source=feed')
        a.edition_topics=[topic];b.edition_topics=[topic];db.session.commit()
        self.assertEqual(editorial.active_topics(),[])
        c=self.article(3,['geopolitiek'],url='https://two.test/nieuws')
        c.edition_topics=[topic];db.session.commit()
        active=editorial.active_topics()
        self.assertEqual([(t['count'],t['sources']) for t in active],[(2,2)])
        response=self.client.get('/actueel')
        self.assertEqual(response.status_code,200)
        self.assertIn('Klimaattop',response.get_data(as_text=True))
        for article in (a,b,c):
            article.published_at=article.created_at=datetime.now(timezone.utc).replace(tzinfo=None)-timedelta(days=8)
        db.session.commit()
        self.assertEqual(editorial.active_topics(),[])
        self.assertEqual(EditionTopic.query.count(),1)

    def test_topic_routes_and_footer_order_preserve_full_summary(self):
        a=self.article(1,['politiek','economie'])
        a.edition_topics=[EditionTopic(label='Klimaattop',slug='klimaattop')]
        db.session.commit()
        response=self.client.get('/actueel/klimaattop')
        body=response.get_data(as_text=True)
        self.assertEqual(response.status_code,200)
        self.assertIn('Klimaattop',body)
        self.assertIn(a.summary,body)
        self.assertLess(body.index('article-title'),body.index('edition-card-labels'))
        self.assertLess(body.index('article-footer'),body.index('edition-card-labels'))
        self.assertIn('data-topic="klimaattop"',body)
        self.assertEqual(self.client.get('/actueel/missing').status_code,404)
        self.assertEqual(self.client.get('/overig').status_code,200)
        legacy=self.client.get('/').get_data(as_text=True)
        self.assertNotIn('href="/actueel',legacy)


class TopicMigration(unittest.TestCase):
    def test_topic_tables_are_additive_and_downgrade_preserves_articles(self):
        path=Path(__file__).resolve().parents[1]/'migrations/versions/0026_edition_topics.py'
        spec=importlib.util.spec_from_file_location('topic_migration',path)
        migration=importlib.util.module_from_spec(spec);spec.loader.exec_module(migration)
        engine=create_engine('sqlite://')
        with engine.begin() as conn:
            conn.execute(text('CREATE TABLE articles (id INTEGER PRIMARY KEY, summary TEXT)'))
            conn.execute(text("INSERT INTO articles VALUES(1,'Oorspronkelijk')"))
            with Operations.context(MigrationContext.configure(conn)):migration.upgrade()
            self.assertIn('edition_topics',inspect(conn).get_table_names())
            self.assertEqual(conn.execute(text('SELECT summary FROM articles')).scalar(),'Oorspronkelijk')
            with Operations.context(MigrationContext.configure(conn)):migration.downgrade()
            self.assertEqual(inspect(conn).get_table_names(),['articles'])
