import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
from openai import APIConnectionError, APIStatusError

from app.config import Config
from app.services import llm

REQ = httpx.Request('POST', 'http://homeai/v1/chat/completions')


def status_error(code):
    return APIStatusError('x', response=httpx.Response(code, request=REQ), body=None)


class CloudFirst(unittest.TestCase):
    """Hosted model first; home models when homeai says the cloud cannot answer."""

    def setUp(self):
        self.addCleanup(patch.stopall)
        for key, value in {'LLM_BASE_URL': 'http://local/v1', 'LLM_AB_ENABLED': True,
                           'LLM_NANO_MODEL': 'jan', 'LLM_MODEL': '', 'TOWN': 'wageningen',
                           'LLM_CLOUD_MODEL': 'haiku', 'LLM_CLOUD_RETRY_SECONDS': 600}.items():
            patch.object(Config, key, value).start()
        patch.object(llm, '_load_choice', None).start()
        patch.object(llm, '_cloud_down_until', 0.0).start()
        patch.object(llm.time, 'sleep').start()
        patch.object(llm, '_homeai_idle', return_value=False).start()
        patch.object(llm, '_writing_backlog', return_value=0).start()
        self.home, self.cloud = Mock(), Mock()
        patch.object(llm, '_get_client', return_value=self.home).start()
        patch.object(llm, '_get_cloud_client', return_value=self.cloud).start()
        self.content = json.dumps({'title': 'Kop', 'summary': 'Tekst.', 'geo_scope': 'local', 'topics': []})
        self.home.chat.completions.create.side_effect = self.respond
        self.cloud.chat.completions.create.side_effect = self.respond

    def respond(self, **kw):
        return SimpleNamespace(model=kw['model'], choices=[SimpleNamespace(message=SimpleNamespace(content=self.content))])

    def test_writing_goes_to_the_cloud_with_its_marker(self):
        model = llm.choose_writing_model()
        self.assertEqual(model, 'haiku')
        result = llm.rewrite_article('Kop', 'Bron', {'town': 'Wageningen'}, model=model)
        self.assertEqual(result[1], '✶ Tekst.')
        self.assertEqual(self.cloud.chat.completions.create.call_args.kwargs['model'], 'haiku')
        self.home.chat.completions.create.assert_not_called()

    def test_nano_and_categorization_use_the_cloud(self):
        self.content = '{"worthy": true}'
        llm.evaluate_frontpage_worthy('Kop', '✶ Samenvatting')
        args = self.cloud.chat.completions.create.call_args.kwargs
        self.assertEqual(args['model'], 'haiku')
        self.assertNotIn('✶', args['messages'][0]['content'])

    def test_failed_writing_is_handed_back_then_written_at_home(self):
        model = llm.choose_writing_model()
        self.cloud.chat.completions.create.side_effect = status_error(503)   # key expired, say
        self.assertIsNone(llm.rewrite_article('Kop', 'Bron', {'town': 'Wageningen'}, model=model))
        self.assertTrue(llm.last_call_unreachable())        # extractor refunds the attempt
        self.home.chat.completions.create.assert_not_called()  # never relabelled
        # The next attempt is assigned a home model and marked as such.
        model = llm.choose_writing_model()
        self.assertEqual(model, 'jan')
        result = llm.rewrite_article('Kop', 'Bron', {'town': 'Wageningen'}, model=model)
        self.assertEqual(result[1], '✦ Tekst.')
        self.assertEqual(self.cloud.chat.completions.create.call_count, 1)  # no retries while down

    def test_haiku_assigned_before_an_outage_is_not_sent(self):
        self.cloud.chat.completions.create.side_effect = APIConnectionError(request=REQ)
        llm.evaluate_frontpage_worthy('Kop', 'x')            # nano call trips the outage
        self.assertIsNone(llm.rewrite_article('Kop', 'Bron', {'town': 'Wageningen'}, model='haiku'))
        self.assertTrue(llm.last_call_unreachable())
        self.assertEqual(self.cloud.chat.completions.create.call_count, 1)

    def test_nano_falls_back_within_the_same_call(self):
        self.content = '{"worthy": true}'
        self.cloud.chat.completions.create.side_effect = status_error(401)
        self.assertTrue(llm.evaluate_frontpage_worthy('Kop', 'x'))
        self.assertEqual(self.home.chat.completions.create.call_args.kwargs['model'], 'jan')

    def test_cloud_comes_back_after_the_retry_window(self):
        self.cloud.chat.completions.create.side_effect = status_error(429)
        llm.evaluate_frontpage_worthy('Kop', 'x')
        self.assertEqual(llm.choose_writing_model(), 'jan')
        llm._cloud_down_until = 0.0
        self.assertEqual(llm.choose_writing_model(), 'haiku')

    def test_bad_request_is_not_an_outage(self):
        self.cloud.chat.completions.create.side_effect = status_error(400)
        self.assertIsNone(llm.rewrite_article('Kop', 'Bron', {'town': 'Wageningen'}, model='haiku'))
        self.assertFalse(llm.last_call_unreachable())
        self.assertEqual(llm.choose_writing_model(), 'haiku')

    def test_health_check_asks_the_cloud_first_then_home(self):
        def health(cloud_state, home_status):
            def urlopen(url, timeout):
                if url.startswith(Config.LLM_CLOUD_BASE_URL.removesuffix('/v1')):
                    body = json.dumps({'cloud': {'state': cloud_state}})
                    return io.BytesIO(body.encode())
                if home_status != 200:
                    raise OSError(home_status)
                return Mock(__enter__=lambda s: SimpleNamespace(status=200), __exit__=lambda *a: False)
            with patch.object(llm.urllib.request, 'urlopen', side_effect=urlopen):
                return llm.llm_reachable()
        self.assertTrue(health('ready', 503))
        self.assertTrue(health('down', 200))
        self.assertFalse(health('down', 503))
        llm._cloud_down_until = llm.time.monotonic() + 60
        self.assertFalse(health('ready', 503))   # just failed: do not start a batch on it

    def test_markers_strip_for_every_model(self):
        for marker in llm.SUMMARY_MARKERS.values():
            self.assertEqual(llm.strip_summary_markers(marker + ' Tekst'), 'Tekst')

    def test_no_cloud_configured_keeps_home_behaviour(self):
        Config.LLM_CLOUD_MODEL = ''
        self.assertEqual(llm.choose_writing_model(), 'jan')
        self.content = '{"worthy": true}'
        llm.evaluate_frontpage_worthy('Kop', 'x')
        self.cloud.chat.completions.create.assert_not_called()


if __name__ == '__main__':
    unittest.main()
