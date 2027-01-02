import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock, patch

import main


def maya_time(seconds_ago):
    return (datetime.now(timezone(timedelta(hours=2))) - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%dT%H:%M:%S.00")


def row(rid, title="עסקה", company="חברה", ctype=1, form="ת053", age=60):
    return {"id": rid, "title": title, "publishDate": maya_time(age), "formId": form,
            "companies": [{"name": company, "companyType": ctype}]}


def response(status=200, body=None):
    r = Mock(status_code=status, headers={"Content-Type": "application/json"})
    r.json.return_value = body
    return r


class MayaIntakeTests(unittest.TestCase):
    def setUp(self):
        self.state = main.State(':memory:')
        self.winter = patch.object(main, "maya_publish_epoch", side_effect=self.epoch)

    def epoch(self, value):
        return datetime.fromisoformat(value[:19]).replace(tzinfo=timezone(timedelta(hours=2))).timestamp()

    def tearDown(self):
        self.state.db.close()

    def poll(self, rows, detail_title="כותרת מלאה - פרטים"):
        with self.winter, patch.object(main.requests, "post", return_value=response(body=rows)), \
                patch.object(main.requests, "get", return_value=response(body={"title": detail_title})):
            main.maya_poll(self.state)

    def jobs(self):
        return self.state.db.execute("SELECT id,subject,url,status FROM jobs ORDER BY id").fetchall()

    def test_first_run_records_without_queueing(self):
        self.poll([row(1), row(2)])
        self.assertEqual(self.jobs(), [])
        self.poll([row(3), row(2), row(1)])
        self.assertEqual([j[0] for j in self.jobs()], ["3"])

    def test_new_report_gets_full_title_and_report_url(self):
        self.poll([row(1)])
        self.poll([row(5, company="בלו וייב-ש"), row(1)], detail_title="עסקת הורייזן: השלמת הפעילה הראשונה")
        rid, subject, url, status = self.jobs()[0]
        self.assertEqual((rid, status), ("5", "pending"))
        self.assertEqual(subject, "בלו וייב-ש - עסקת הורייזן: השלמת הפעילה הראשונה")
        self.assertEqual(url, "https://maya.tase.co.il/reports/details/5")
        self.assertEqual(main.report_id(url), "5")
        self.assertIsNotNone(self.state.db.execute("SELECT received FROM timing WHERE id='5'").fetchone()[0])

    def test_report_already_from_email_is_not_duplicated(self):
        self.poll([row(1)])
        self.state.db.execute("INSERT INTO jobs(id,subject,date,url) VALUES ('7','ממייל','d','u')")
        self.poll([row(7), row(1)])
        self.assertEqual(self.jobs(), [("7", "ממייל", "u", "pending")])

    def test_each_report_is_queued_once(self):
        self.poll([row(1)])
        self.poll([row(8), row(1)])
        self.state.db.execute("UPDATE jobs SET status='done' WHERE id='8'")
        self.poll([row(8), row(1)])
        self.assertEqual(self.jobs(), [("8", "חברה - כותרת מלאה - פרטים", "https://maya.tase.co.il/reports/details/8", "done")])

    def test_lower_id_published_later_is_still_caught(self):
        self.poll([row(100)])
        self.poll([row(50), row(100)])  # scheduled report: older id, newer publication
        self.assertEqual([j[0] for j in self.jobs()], ["50"])

    def test_noise_and_old_reports_skipped(self):
        self.poll([row(1)])
        self.poll([row(2, company="איביאי קרנות נאמנות", ctype=2, form="ק109"),
                   row(3, company="הודעות בורסה"),
                   row(4, age=3 * 86400), row(1)])
        self.assertEqual(self.jobs(), [])

    def test_blocked_list_raises_for_backoff(self):
        with patch.object(main.requests, "post", return_value=response(403, None)):
            with self.assertRaises(main.MayaListBlocked):
                main.maya_poll(self.state)

    def test_can_be_disabled(self):
        with patch.dict(main.os.environ, {"MAYA_LIST_INTAKE": "0"}), \
                patch.object(main.requests, "post", side_effect=AssertionError("no call")):
            main.maya_poll(self.state)

    def test_israel_time_zone(self):
        winter = main.maya_publish_epoch("2027-01-01T09:00:00.00")
        summer = main.maya_publish_epoch("2027-07-01T09:00:00.00")
        self.assertEqual(datetime.fromtimestamp(winter, timezone.utc).hour, 7)
        self.assertEqual(datetime.fromtimestamp(summer, timezone.utc).hour, 6)


if __name__ == "__main__":
    unittest.main()
