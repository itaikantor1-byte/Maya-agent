import json
import os
import unittest
from unittest.mock import Mock, patch

import main

ANSWER = {"decision": "not_material", "duplicate_of": "", "company": "חברה", "title": "כותרת",
          "reported_at": "", "summary": "תקציר בעברית", "importance": "חשיבות בעברית", "impact": "לא ניתן לקבוע",
          "confidence": "בינונית", "missing": "", "facts": []}


def reply(content, status=200, finish="stop"):
    r = Mock(status_code=status, ok=status < 400)
    r.json.return_value = {"choices": [{"finish_reason": finish, "message": {"content": content}}]}
    r.raise_for_status = Mock(side_effect=None if status < 400 else main.requests.HTTPError(response=r))
    return r


class CompatProviderTests(unittest.TestCase):
    def setUp(self):
        self.state = main.State(':memory:')
        self.network = patch('requests.sessions.Session.request', side_effect=AssertionError('network forbidden'))
        self.network.start()

    def tearDown(self):
        self.network.stop()
        self.state.db.close()

    def test_slots_from_env_in_order_after_gemini(self):
        env = {'COMPAT_1_URL': 'https://api.example-one.test/v1', 'COMPAT_1_KEY': 'k1', 'COMPAT_1_MODEL': 'm1',
               'COMPAT_1_NAME': 'Cerebras', 'COMPAT_2_URL': 'https://two.test/v1/chat/completions',
               'COMPAT_2_KEY': 'k2', 'COMPAT_2_MODEL': 'm2', 'COMPAT_2_MAX_CHARS': '30000',
               'COMPAT_3_URL': 'http://insecure.test/v1', 'COMPAT_3_KEY': 'k3', 'COMPAT_3_MODEL': 'm3',
               'COMPAT_4_URL': 'https://incomplete.test/v1', 'MISTRAL_API_KEY': 'm', 'GEMINI_MODELS': 'g'}
        with patch.dict(os.environ, env, clear=False):
            names = [p for p, _ in main.provider_routes('g', 'gk')]
            slots = main.compat_providers()
        self.assertEqual(names[:4], ['gemini:g', 'compat:cerebras', 'compat:compat2'])
        self.assertEqual(slots[0]['url'], 'https://api.example-one.test/v1/chat/completions')
        self.assertEqual(slots[1]['url'], 'https://two.test/v1/chat/completions')
        self.assertEqual(slots[1]['max_chars'], 30000)
        self.assertEqual(len(slots), 2)  # http and incomplete slots ignored

    def test_compat_used_when_gemini_exhausted(self):
        env = {'COMPAT_1_URL': 'https://api.example-one.test/v1', 'COMPAT_1_KEY': 'k1', 'COMPAT_1_MODEL': 'm1'}
        self.state.set('gemini:g_resume', main.time.time() + 3600)
        with patch.dict(os.environ, env), patch.object(main.requests, 'post', return_value=reply(json.dumps(ANSWER, ensure_ascii=False))) as post:
            result = main.route_analysis(self.state, [{'text': 'מקור: x'}, {'text': 'דיווח'}], {}, 'g', 'gk')
        self.assertEqual(result['provider'], 'compat:compat1')
        self.assertEqual(post.call_args.args[0], 'https://api.example-one.test/v1/chat/completions')
        self.assertEqual(post.call_args.kwargs['json']['model'], 'm1')
        self.assertEqual(post.call_args.kwargs['headers']['Authorization'], 'Bearer k1')

    def test_response_format_dropped_on_400_and_fenced_json_accepted(self):
        fenced = "```json\n" + json.dumps(ANSWER, ensure_ascii=False) + "\n```"
        with patch.object(main.requests, 'post', side_effect=[reply('', status=400), reply(fenced)]) as post:
            result = main.analyze_chat([{'text': 'דיווח'}], {}, 'https://x.test/v1/chat/completions', 'k', 'm', 'x')
        self.assertIn('response_format', post.call_args_list[0].kwargs['json'])
        self.assertNotIn('response_format', post.call_args_list[1].kwargs['json'])
        self.assertEqual(result['decision'], 'not_material')

    def test_too_long_input_skips_provider_without_request(self):
        with patch.object(main.requests, 'post') as post:
            with self.assertRaises(ValueError):
                main.analyze_chat([{'text': 'א' * 500}], {}, 'https://x.test/v1/chat/completions', 'k', 'm', 'x', max_chars=100)
            post.assert_not_called()


class OpenRouterChatTests(unittest.TestCase):
    def setUp(self):
        self.state = main.State(':memory:')

    def tearDown(self):
        self.state.db.close()

    def test_text_reports_use_chat_api_with_large_budget_and_low_reasoning(self):
        self.state.set('gemini:g_resume', main.time.time() + 3600)
        with patch.dict(os.environ, {'OPENROUTER_API_KEY': 'k', 'GEMINI_MODELS': 'g'}), \
                patch.object(main, 'bounded_analysis_post', return_value=reply(json.dumps(ANSWER, ensure_ascii=False))) as post:
            result = main.route_analysis(self.state, [{'text': 'דיווח'}], {}, 'g', 'gk')
        body = post.call_args.kwargs['json']
        self.assertEqual(post.call_args.args[0], 'https://openrouter.ai/api/v1/chat/completions')
        self.assertEqual(body['model'], 'openrouter/free')
        self.assertEqual(body['max_tokens'], 12000)
        self.assertEqual(body['reasoning'], {'effort': 'low', 'exclude': True})
        self.assertEqual(result['provider'], 'openrouter')

    def test_cut_off_answer_retries_in_two_minutes(self):
        self.state.set('gemini:g_resume', main.time.time() + 3600)
        with patch.dict(os.environ, {'OPENROUTER_API_KEY': 'k', 'GEMINI_MODELS': 'g'}), \
                patch.object(main, 'bounded_analysis_post', return_value=reply('{"decision"', finish='length')):
            with self.assertRaises(main.WorkDeferred):
                main.route_analysis(self.state, [{'text': 'דיווח'}], {}, 'g', 'gk')
        waits = [float(v) - main.time.time() for k, v in self.state.db.execute(
            "SELECT k,v FROM meta WHERE k LIKE 'openrouter:payload:%'")]
        self.assertEqual(len(waits), 1)
        self.assertLess(waits[0], 130)
        self.assertIsNone(self.state.get('openrouter_resume'))  # other reports keep using it


class OpenRouterStatusTests(unittest.TestCase):
    def test_logs_limits_without_key_or_label(self):
        body = {"data": {"label": "sk-or-v1-abc...xyz", "usage": 0, "limit": None, "is_free_tier": False,
                         "rate_limit": {"requests": 20, "interval": "10s"}, "free_requests_per_day": 1000}}
        response = Mock(status_code=200, ok=True)
        response.json.return_value = body
        with patch.object(main.requests, 'get', return_value=response) as get, \
                self.assertLogs(main.LOG, 'INFO') as logs:
            safe = main.openrouter_key_status('secret-key')
        self.assertEqual(get.call_args.args[0], 'https://openrouter.ai/api/v1/key')
        self.assertEqual(safe['free_requests_per_day'], 1000)
        self.assertEqual(safe['is_free_tier'], False)
        self.assertEqual(safe['rate_limit.interval'], '10s')
        text = ' '.join(logs.output)
        self.assertNotIn('secret-key', text)
        self.assertNotIn('sk-or', text)

    def test_failure_does_not_raise(self):
        with patch.object(main.requests, 'get', side_effect=main.requests.ConnectionError()):
            self.assertIsNone(main.openrouter_key_status('k'))


if __name__ == '__main__':
    unittest.main()
