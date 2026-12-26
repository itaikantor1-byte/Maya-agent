import imaplib
import os
import tempfile
import time
import unittest
from unittest.mock import patch

import main
import subscribers

HOUR = 3600


class MailOutageTests(unittest.TestCase):
    def setUp(self):
        self.state = main.State(":memory:")
        subscribers.init(self.state.db)
        self.state.db.execute("INSERT INTO subscriber_meta VALUES ('owner','1')")
        self.state.db.execute("INSERT INTO subscribers(chat,name,status) VALUES ('2','sub','active')")
        self.state.db.commit()
        self.now = 1_800_000_000.0
        for patcher in (patch.object(main, "STARTED", self.now - 30 * 24 * HOUR), patch.dict(main.LAST_ERROR, clear=True)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(self.state.db.close)

    def tick(self, at):
        with patch.object(main.time, "time", return_value=at):
            main.mail_watchdog(self.state, "999")

    def messages(self):
        return self.state.db.execute("SELECT chat,text FROM subscriber_messages ORDER BY rowid").fetchall()

    def test_first_run_only_sets_the_starting_point(self):
        self.tick(self.now)
        self.assertEqual(float(self.state.get("mail_ok")), self.now)
        self.assertEqual(self.messages(), [])

    def test_short_failure_is_silent(self):
        self.state.set("mail_ok", self.now)
        self.tick(self.now + 19 * 60)
        self.state.set("mail_ok", self.now + 19 * 60)
        self.tick(self.now + 20 * 60)
        self.assertEqual(self.messages(), [])

    def test_one_notice_to_the_owner_only_with_the_reason(self):
        self.state.set("mail_ok", self.now)
        main.LAST_ERROR["mail"] = "LOGIN command error: BAD"
        for minute in range(20, 60):
            self.tick(self.now + minute * 60)
        self.assertEqual(len(self.messages()), 1)
        chat, text = self.messages()[0]
        self.assertEqual(chat, "1")
        self.assertIn("20 דקות", text)
        self.assertIn("LOGIN command error: BAD", text)

    def test_daily_reminder_then_recovery_with_missed_count(self):
        self.state.set("mail_ok", self.now)
        for hour in range(1, 90):
            self.tick(self.now + hour * HOUR)
        self.assertEqual(len(self.messages()), 4)  # first notice, then after 24, 48 and 72 hours
        back = self.now + 90 * HOUR
        self.state.db.executemany("INSERT INTO timing(id,received) VALUES (?,?)", [
            ("before", self.now - HOUR), ("old1", self.now + HOUR), ("old2", self.now + 60 * HOUR),
            ("fresh", back - HOUR)])
        self.state.set("mail_ok", back)
        self.tick(back + 60)
        self.tick(back + 120)
        self.assertEqual(len(self.messages()), 5)
        self.assertIn("4 ימים", self.messages()[-1][1])
        self.assertIn("2 דיווחים", self.messages()[-1][1])

    def test_a_second_outage_is_reported_again(self):
        self.state.set("mail_ok", self.now)
        self.tick(self.now + HOUR)
        self.state.set("mail_ok", self.now + 2 * HOUR)
        self.tick(self.now + 2 * HOUR)
        self.tick(self.now + 3 * HOUR)
        self.assertEqual(["⚠️", "✅", "⚠️"], [text.split()[0] for _, text in self.messages()])

    def test_restart_after_downtime_waits_for_the_mail_loop(self):
        self.state.set("mail_ok", self.now - 5 * HOUR)
        with patch.object(main, "STARTED", self.now):
            self.tick(self.now + 60)
            self.assertEqual(self.messages(), [])
            self.tick(self.now + 301)
        self.assertEqual(len(self.messages()), 1)

    def test_falls_back_to_the_configured_chat(self):
        self.state.db.execute("DELETE FROM subscriber_meta WHERE k='owner'")
        self.state.db.commit()
        self.state.set("mail_ok", self.now)
        self.tick(self.now + HOUR)
        self.assertEqual(self.messages()[0][0], "999")

    def test_notice_is_delivered_through_the_owner_queue(self):
        self.state.set("mail_ok", self.now)
        self.tick(self.now + HOUR)
        with patch.object(subscribers, "api", return_value={"ok": True, "result": {"message_id": 5}}) as api:
            subscribers.deliver(self.state, "t", "999")
            subscribers.deliver(self.state, "t", "999")
        api.assert_called_once()
        self.assertEqual(api.call_args.args[2]["chat_id"], "1")


class MailLoopTests(unittest.TestCase):
    def run_once(self, path, name, action):
        with patch.object(main.STOP, "is_set", side_effect=[False, True]), patch.object(main.STOP, "wait"):
            main.run_loop(path, name, 30, action, ())
        state = main.State(path)
        self.addCleanup(state.db.close)
        return state.get("mail_ok")

    def test_only_a_successful_mail_cycle_moves_the_clock(self):
        def fail(state):
            raise imaplib.IMAP4.error("LOGIN command error: BAD [b'Failed to parse']")
        with tempfile.TemporaryDirectory() as folder, patch.dict(main.LAST_ERROR, clear=True):
            path = os.path.join(folder, "s.sqlite3")
            self.assertIsNone(self.run_once(path, "mail", fail))
            self.assertIn("Failed to parse", main.LAST_ERROR["mail"])
            self.assertIsNone(self.run_once(path, "delivery", lambda state: None))
            self.assertAlmostEqual(float(self.run_once(path, "mail", lambda state: None)), time.time(), delta=5)


if __name__ == "__main__":
    unittest.main()
