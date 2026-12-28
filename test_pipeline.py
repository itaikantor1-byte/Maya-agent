import json
import os
import time
import unittest
from unittest.mock import Mock, patch

import main


def api_response(payload, status=200):
    return Mock(status_code=status, headers={"Content-Type": "application/json; charset=utf-8"},
                json=Mock(return_value=payload))


REPORT = {"id": 1784922, "title": "דוח רבעון 3 לשנת 2026",
          "companies": [{"companyId": 715, "name": "אזורים"}],
          "attachments": [
              {"fileType": "htm", "url": "rhtm/1784001-1785000/H1784922.htm"},
              {"fileType": "pdf1", "url": "rpdf/1784001-1785000/P1784922-00.pdf"},
              {"fileType": "xbrl", "url": "xbrl/1784001-1785000/X1784922.xbrl"}]}
URL = "https://maya.tase.co.il/reports/details/1784922"


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.state = main.State(':memory:')
        self.network = patch('requests.sessions.Session.request', side_effect=AssertionError('network forbidden'))
        self.network.start()
        self.env = patch.dict(os.environ, {'GROQ_API_KEY': '', 'OPENROUTER_API_KEY': '', 'OPENAI_API_KEY': ''})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.network.stop()
        self.state.db.close()

    def add_job(self, rid, subject, received=None):
        self.state.db.execute("INSERT INTO jobs(id,subject,url) VALUES (?,?,?)",
                              (rid, subject, "https://maya.tase.co.il/reports/details/" + rid))
        self.state.db.execute("INSERT INTO timing(id,received) VALUES (?,?)", (rid, received or time.time()))
        self.state.db.commit()

    def test_api_lists_documents_without_browser(self):
        context = {}
        with patch.object(main.requests, 'get', return_value=api_response(REPORT)), \
                patch.object(main, 'browser_documents') as browser:
            urls = main.api_documents(URL, context)
            browser.assert_not_called()
        self.assertEqual(urls, {"https://mayafiles.tase.co.il/rhtm/1784001-1785000/H1784922.htm",
                                "https://mayafiles.tase.co.il/rpdf/1784001-1785000/P1784922-00.pdf"})
        self.assertEqual(context, {"issuer": "715", "issuer_name": "אזורים", "published": "", "title": "דוח רבעון 3 לשנת 2026",
                                   "xbrl_url": "https://mayafiles.tase.co.il/xbrl/1784001-1785000/X1784922.xbrl"})

    def test_api_failure_falls_back_to_browser(self):
        blocked = Mock(status_code=403, headers={"Content-Type": "text/html"})
        with patch.object(main.requests, 'get', return_value=blocked), \
                patch.object(main, 'browser_documents', return_value={"https://mayafiles.tase.co.il/a.htm"}) as browser, \
                patch.object(main, 'download', return_value={"text": "x" * 200}):
            docs, parts = main.collect_documents(URL, {})
        browser.assert_called_once()
        self.assertEqual(docs, ["https://mayafiles.tase.co.il/a.htm"])

    def test_api_rejects_foreign_host_and_linked_filings(self):
        bad = dict(REPORT, attachments=[{"fileType": "pdf", "url": "rpdf/payload.exe"}])
        with patch.object(main.requests, 'get', return_value=api_response(bad)):
            with self.assertRaises(main.BrowserNeeded):
                main.api_documents(URL)
        linked = dict(REPORT, title='תוצאות רבעון 3 לשנת 2026 פורסמו בחו"ל')
        with patch.object(main.requests, 'get', return_value=api_response(linked)):
            with self.assertRaises(main.BrowserNeeded):
                main.api_documents(URL)

    def test_routine_closed_without_documents_or_model(self):
        self.add_job('1', 'הפניקס-מניות רדומות-שינוי במספר המניות')
        self.add_job('2', 'חברה-דוח רבעון 3 לשנת 2026')
        with patch.object(main, 'evaluate', side_effect=main.WorkDeferred(60)) as evaluate:
            main.process(self.state, 'model', 'key')
        self.assertEqual(evaluate.call_args.args[1], '2')
        status, analysis = self.state.db.execute("SELECT status,analysis FROM jobs WHERE id='1'").fetchone()
        self.assertEqual(status, 'done')
        self.assertEqual(json.loads(analysis)['analysis']['rule'], 'dormant_shares')
        self.assertEqual(self.state.db.execute("SELECT COUNT(*) FROM outbox").fetchone()[0], 0)

    def test_holdings_without_insurer_skips_model(self):
        self.add_job('5', 'חברה-שינוי החזקות בעלי עניין/נושאי משרה')
        parts = [{"text": "מקור: x"}, {"text": "המחזיק: ישראל ישראלי, דירקטור. כמות 1,000"}]
        with patch.object(main, 'collect_documents', return_value=(["x"], parts)), \
                patch.object(main, 'analyze_with_backup') as model:
            a, _, _ = main.evaluate(self.state, '5', 'u', 'model', 'key')
            model.assert_not_called()
        self.assertEqual(a['decision'], 'not_material')
        self.assertEqual(a['rule'], 'interested_party_holdings_no_insurer')

    def test_holdings_naming_insurer_reaches_model(self):
        self.add_job('6', 'אלביט-שינוי החזקות בעלי עניין')
        parts = [{"text": "המחזיק: הראל השקעות בביטוח ושירותים פיננסיים"}]
        with patch.object(main, 'collect_documents', return_value=(["x"], parts)), \
                patch.object(main, 'analyze_with_backup', return_value={'decision': 'material',
                    'importance': 'חדש: שינוי במעמד; ביחס לחברה: שינוי בבעלי עניין; השפעה: שינוי החזקה; תנאים: לפי הדיווח הנוכחי'}) as model:
            a, _, _ = main.evaluate(self.state, '6', 'u', 'model', 'key')
            model.assert_called_once()
        self.assertEqual(a['decision'], 'material')

    def test_stale_alert_not_sent(self):
        self.add_job('7', 'חברה-עסקה מהותית', received=time.time() - 3 * 86400)
        self.state.db.execute("INSERT INTO outbox(id,text) VALUES ('7','late alert')")
        self.state.db.commit()
        main.deliver(self.state, 'fake', 'fake')  # network patch would raise if a send were attempted
        self.assertEqual(self.state.db.execute("SELECT status FROM outbox").fetchone()[0], 'skipped_stale')

    def test_health_summary(self):
        self.add_job('8', 'הפניקס-מניות רדומות')
        self.add_job('9', 'חברה-עסקה מהותית')
        main.prefilter(self.state)
        h = main.health(self.state)
        self.assertEqual(h['pending'], 1)
        self.assertEqual(h['closed_by_rule'], {'dormant_shares': 1})
        self.assertEqual(h['provider_cooldown_seconds'], {})


if __name__ == '__main__':
    unittest.main()
