import json
import os
import sys
import types
import unittest
from unittest.mock import Mock, patch
import main


class QueueTests(unittest.TestCase):
    def setUp(self):
        self.state = main.State(':memory:')
        # Hard stop: tests must never contact Gmail, AI, Render or Telegram.
        self.network = patch('requests.sessions.Session.request', side_effect=AssertionError('network forbidden'))
        self.network.start()
        self.env = patch.dict(os.environ, {'GROQ_API_KEY':'', 'OPENROUTER_API_KEY':'', 'OPENAI_API_KEY':''})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.network.stop()
        self.state.db.close()

    def test_safe_failure_reason_codes(self):
        for message, reason in [("schema", "schema"), ("PDF requires visual analysis", "pdf_requires_vision"),
                                ("material analysis must be in Hebrew", "non_hebrew"),
                                ("incomplete backup response", "incomplete_response")]:
            self.assertEqual(main.analysis_failure_reason(ValueError(message)), reason)
        self.assertEqual(main.analysis_failure_reason(ValueError("secret-model-response")), "unspecified")
        self.assertEqual(main.analysis_failure_reason(KeyError("secret-key")), "response_shape")
        self.assertEqual(main.analysis_failure_reason(json.JSONDecodeError("bad", "secret", 0)), "invalid_json")

    def test_document_timeout_uses_bounded_short_retries_without_replay(self):
        browser_api = types.ModuleType('playwright.sync_api')
        browser_api.TimeoutError = type('TimeoutError', (Exception,), {})
        with patch.dict(sys.modules, {'playwright.sync_api': browser_api}):
            self.assertTrue(main.is_document_timeout(browser_api.TimeoutError('private URL')))
            self.assertFalse(main.is_document_timeout(ValueError('not a timeout')))
        for n, error in enumerate((main.requests.ReadTimeout(), TimeoutError())):
            rid = str(800+n)
            self.state.db.execute("INSERT INTO jobs(id,subject,url) VALUES (?,?,?)", (rid, 'חברה-אירועים ועסקאות', 'source'))
            self.state.db.commit()
            with patch.object(main, 'evaluate', side_effect=error), patch.object(main.time, 'time', return_value=1000):
                main.process(self.state, 'model', 'key')
            self.assertEqual(self.state.db.execute('SELECT attempts,due,status FROM jobs WHERE id=?',(rid,)).fetchone(),(1,1060,'pending'))
            with patch.object(main, 'evaluate', side_effect=error), patch.object(main.time, 'time', return_value=1060):
                main.process(self.state, 'model', 'key')
            self.assertEqual(self.state.db.execute('SELECT attempts,due,status FROM jobs WHERE id=?',(rid,)).fetchone(),(2,1180,'pending'))
            with patch.object(main, 'evaluate', side_effect=error), patch.object(main.time, 'time', return_value=1180):
                main.process(self.state, 'model', 'key')
            self.assertEqual(self.state.db.execute('SELECT status FROM jobs WHERE id=?',(rid,)).fetchone()[0],'unverified')
        with patch.object(main, 'evaluate') as evaluate:
            main.process(self.state, 'model', 'key')
            evaluate.assert_not_called()
        self.assertEqual(self.state.db.execute('SELECT COUNT(*) FROM outbox').fetchone()[0],0)

    def test_other_document_failures_keep_existing_cooldown(self):
        self.state.db.execute("INSERT INTO jobs(id,subject,url) VALUES ('900','חברה-אירועים ועסקאות','source')")
        self.state.db.commit()
        with patch.object(main, 'evaluate', side_effect=main.Retryable('document HTTP 403')), patch.object(main.time, 'time', return_value=1000):
            main.process(self.state, 'model', 'key')
        self.assertEqual(self.state.db.execute("SELECT attempts,due FROM jobs WHERE id='900'").fetchone(),(1,1900))

    def test_all_companies_officer_updates(self):
        self.assertTrue(main.excluded_notice('דלתא-שינוי החזקות נושאי משרה'))
        for title in ['בזק-שינוי אחזקות נושאי משרה', 'מינוי נושא משרה', 'סיום כהונת מנכ״ל', 'Appointment of CEO', 'Director remuneration']:
            self.assertTrue(main.excluded_notice(title), title)
        for s in ['דלתא גליל - החזקות בעלי עניין ונושאי משרה', 'דלתא-דוח רבעוני ועדכון אחזקות נושאי משרה',
                  'דלתא-שינוי החזקות נושאי משרה; הפכה לבעלת עניין-הראל', 'דלתא-עסקה מהותית']:
            self.assertFalse(main.excluded_notice(s), s)

    def test_priority_and_deferred_job_does_not_block_next(self):
        for rid, subject in [('1','חברה-חדלה להיות בעלת עניין-הראל'), ('2','חברה-מיזוג'), ('3','חברה-דוח רבעון 3')]:
            self.state.db.execute('INSERT INTO jobs(id,subject) VALUES (?,?)',(rid,subject))
        self.state.db.commit()
        with patch.object(main,'evaluate',side_effect=main.WorkDeferred(60)) as evaluate:
            order=[]
            for _ in range(3):
                main.process(self.state,'model','key')
                order.append(evaluate.call_args.args[1])
        # User priority: insurer status and deals before financial reports; a deferred job never blocks the next.
        self.assertEqual(order,['1','2','3'])
        self.assertEqual(self.state.db.execute('SELECT sum(attempts) FROM jobs').fetchone()[0],0)

    def test_event_headings_for_key_events(self):
        base = {"decision": "material", "company": "חברה", "title": "כותרת", "reported_at": "", "summary": "תקציר",
                "importance": "חשיבות", "impact": "חיובי", "confidence": "גבוהה", "missing": "", "sector": ""}
        cases = [("משק אנרגיה-החל להיות בעל ענין- הפניקס פיננסים", "🏦"),
                 ("אורמת-הסכם לרכישת הקומפלקס הגיאותרמי", "🤝"),
                 ("רמי לוי-דוח רבעון 3 לשנת 2026", "📊"),
                 ("חברה-דיבידנד", "🔴 דיווח מהותי")]
        for subject, mark in cases:
            text = main.alert_text(dict(base), "u", [], subject)
            self.assertIn(mark, text.splitlines()[0], subject)
            self.assertIn("מהותי", text.splitlines()[0], subject)

    def test_listing_approval_is_not_insurer_status_change(self):
        subject = "קבוצת אשטרום-אישור מנכל הבורסה לרישום ניירות ערך למסחר-הקצאה פרטית"
        self.assertNotEqual(main.event_kind(subject), "insurer")
        self.assertIn("רישום למסחר, הקצאה פרטית", main.SYSTEM)

    def test_archives_old_pending_and_outbox_not_sent(self):
        self.state.db.execute("INSERT INTO jobs(id,date) VALUES ('1','Thu, 19 Nov 2026 12:00:00 +0200')")
        self.state.db.execute("INSERT INTO outbox(id,text) VALUES ('1','old')")
        self.state.db.execute("INSERT INTO jobs(id,date) VALUES ('2','Wed, 25 Nov 2026 13:00:00 +0200')")
        main.skip_old_reports(self.state)
        self.assertEqual(self.state.db.execute("SELECT status FROM jobs WHERE id='1'").fetchone()[0],'skipped_cutoff')
        self.assertEqual(self.state.db.execute("SELECT status FROM outbox").fetchone()[0],'skipped_cutoff')
        self.assertEqual(self.state.db.execute("SELECT status FROM jobs WHERE id='2'").fetchone()[0],'pending')

    def test_one_provider_attempt_then_next_route(self):
        with patch.dict(os.environ, {'OPENROUTER_API_KEY':'fake'}), patch.object(main,'analyze',side_effect=main.AnalysisRateLimit('120')) as primary, patch.object(main,'analyze_chat',return_value={'decision':'not_material'}) as backup:
            with self.assertRaises(main.WorkDeferred):
                main.route_analysis(self.state,[{'text':'test'}],{},'model','fake')
            backup.assert_not_called()
            result=main.route_analysis(self.state,[{'text':'test'}],{},'model','fake')
            self.assertEqual(result['decision'],'not_material')
            self.assertEqual(result['provider'],'openrouter')
            self.assertEqual(primary.call_count,1)

    def test_validation_failure_not_reported_as_http_503(self):
        self.state.set('gemini:model_resume', main.time.time()+1000)
        with patch.dict(os.environ, {'OPENROUTER_API_KEY':'fake'}), patch.object(main,'analyze_chat',side_effect=ValueError('sensitive input must not be logged')):
            with self.assertLogs(main.LOG, level='WARNING') as logs:
                with self.assertRaises(main.WorkDeferred):
                    main.route_analysis(self.state,[{'text':'test'}],{},'model','')
        message=' '.join(logs.output)
        self.assertIn('category=validation_or_extraction',message)
        self.assertIn('HTTP=none',message)
        self.assertIn('delay=600s',message)
        self.assertNotIn('sensitive input',message)

    def test_exhausted_credit_long_cooldown(self):
        self.state.set('gemini:model_resume', main.time.time()+1000)
        response=Mock(status_code=429, headers={})
        response.json.return_value={'error':{'code':'credit_balance_exhausted'}}
        error=main.requests.HTTPError(response=response)
        with patch.dict(os.environ,{'OPENROUTER_API_KEY':'fake'}),patch.object(main,'analyze_chat',side_effect=error) as backup:
            with self.assertRaises(main.WorkDeferred): main.route_analysis(self.state,[],{},'model','fake')
            self.assertGreater(float(self.state.get('openrouter_resume')),main.time.time()+21000)
            with self.assertRaises(main.WorkDeferred): main.route_analysis(self.state,[],{},'model','fake')
            self.assertEqual(backup.call_count,1)

    def test_daily_gemini_quota_waits_for_reset_and_tries_next_model(self):
        with patch.dict(os.environ, {'GEMINI_MODELS':'flash,flash-lite'}), patch.object(main,'analyze',side_effect=[main.AnalysisRateLimit(None, 429, 'GenerateRequestsPerDayPerProjectPerModel-FreeTier'), {'decision':'not_material'}]) as gemini:
            with self.assertRaises(main.WorkDeferred): main.route_analysis(self.state,[{'text':'x'}],{},'flash','fake')
            self.assertGreater(float(self.state.get('gemini:flash_resume')), main.time.time()+60)
            result=main.route_analysis(self.state,[{'text':'x'}],{},'flash','fake')
        self.assertEqual(result['provider'],'gemini:flash-lite')
        self.assertEqual(gemini.call_args.args[2],'flash-lite')

    def test_slow_failure_cooldown_counts_from_failure_time(self):
        start = main.time.time()
        def slow(*args, **kwargs):
            raise main.requests.ReadTimeout()
        with patch.object(main.time, 'time', side_effect=[start, start + 240] + [start + 240] * 10), patch.object(main, 'analyze', side_effect=slow):
            with self.assertRaises(main.WorkDeferred):
                main.route_analysis(self.state, [{'text': 'x'}], {}, 'model', 'k')
        self.assertGreaterEqual(float(self.state.get('gemini:model_resume')), start + 300)

    def test_changed_key_clears_only_that_providers_cooldown(self):
        future = str(main.time.time() + 21600)
        with patch.dict(os.environ, {'OPENROUTER_API_KEY': 'old'}):
            main.reset_changed_credentials(self.state, 'model', 'g')
        self.state.set('openrouter_resume', future)
        self.state.set('openrouter:payload:abc', future)
        self.state.set('gemini:model_resume', future)
        with patch.dict(os.environ, {'OPENROUTER_API_KEY': 'old'}):
            main.reset_changed_credentials(self.state, 'model', 'g')  # unchanged: keep pause
        self.assertEqual(self.state.get('openrouter_resume'), future)
        with patch.dict(os.environ, {'OPENROUTER_API_KEY': 'new'}):
            main.reset_changed_credentials(self.state, 'model', 'g')
        self.assertIsNone(self.state.get('openrouter_resume'))
        self.assertIsNone(self.state.get('openrouter:payload:abc'))
        self.assertEqual(self.state.get('gemini:model_resume'), future)
        self.assertNotIn('new', ''.join(v for (v,) in self.state.db.execute('SELECT v FROM meta')))

    def test_daily_budget_keeps_reserve_for_important_reports(self):
        calls = []
        def ok(parts, previous, model, key, **kw):
            calls.append(model)
            return {'decision': 'not_material'}
        with patch.dict(os.environ, {'GEMINI_MODELS': 'a,b', 'GEMINI_DAILY_LIMIT': '3', 'GEMINI_PRIORITY_RESERVE': '1'}), \
                patch.object(main, 'analyze', side_effect=ok):
            for _ in range(2):
                main.route_analysis(self.state, [{'text': 'x'}], {}, 'a', 'k', priority=3)
            self.assertEqual(calls, ['a', 'a'])
            main.route_analysis(self.state, [{'text': 'x'}], {}, 'a', 'k', priority=3)
            self.assertEqual(calls[-1], 'b')      # model a keeps its last request
            main.route_analysis(self.state, [{'text': 'x'}], {}, 'a', 'k', priority=0)
            self.assertEqual(calls[-1], 'a')      # the reserve goes to a financial report
            with self.assertRaises(main.WorkDeferred):
                for _ in range(5):
                    main.route_analysis(self.state, [{'text': 'x'}], {}, 'a', 'k', priority=3)
        h = main.health(self.state)
        self.assertEqual(h['gemini_requests_today'], {'gemini:a': 3, 'gemini:b': 2})

    def test_quota_reset_is_next_0800_utc(self):
        base=1795939200 - 1795939200 % 86400  # midnight UTC
        self.assertEqual(main.next_quota_reset(base+3600), base+8*3600)
        self.assertEqual(main.next_quota_reset(base+9*3600), base+86400+8*3600)

    def test_source_cache_survives_provider_deferral(self):
        self.state.db.execute("INSERT INTO jobs(id,url) VALUES ('123','url')")
        with patch.object(main,'collect_documents',return_value=(['source'],[{'text':'full text'}])) as docs, patch.object(main,'analyze_with_backup',side_effect=main.WorkDeferred()):
            for _ in range(2):
                with self.assertRaises(main.WorkDeferred): main.evaluate(self.state,'123','url','model','fake')
            self.assertEqual(docs.call_count,1)

    def test_scanned_page_does_not_become_nonmaterial(self):
        page=Mock()
        page.extract_text.return_value=''
        with patch('pypdf.PdfReader',return_value=Mock(pages=[page])):
            with self.assertRaises(ValueError):
                main.text_documents([{'inlineData':{'data':'JVBERi0=', 'mimeType':'application/pdf'}}])

    def test_queued_delta_alert_suppressed_without_send(self):
        self.state.db.execute("INSERT INTO jobs(id,subject) VALUES ('1','דלתא-שינוי החזקות נושאי משרה')")
        self.state.db.execute("INSERT INTO outbox(id,text) VALUES ('1','queued')")
        main.deliver(self.state,'fake','fake')
        self.assertEqual(self.state.db.execute('SELECT status FROM outbox').fetchone()[0],'suppressed_preference')


if __name__ == '__main__':
    unittest.main()
