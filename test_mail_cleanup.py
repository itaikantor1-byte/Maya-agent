import os
import time
import unittest
from unittest.mock import Mock, patch

import main


class FakeImap:
    """Minimal Gmail IMAP stand-in: records selects, searches and label stores."""
    def __init__(self, found=(b"55",)):
        self.selected = []
        self.stored = []
        self.found = found

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        return "OK", []

    def list(self):
        return "OK", [b'(\\HasNoChildren) "/" "INBOX"',
                      b'(\\HasNoChildren \\All) "/" "[Gmail]/All Mail"',
                      b'(\\HasNoChildren \\Trash) "/" "[Gmail]/Trash"']

    def response(self, name):
        return name, [b"999"]

    def select(self, folder, readonly=False):
        self.selected.append((folder, readonly))
        return "OK", [b"1"]

    def uid(self, command, *args):
        if command == "search":
            self.search_args = args
            return "OK", [b" ".join(self.found)]
        if command == "store":
            self.stored.append(args)
            return "OK", []
        raise AssertionError(command)


class MailCleanupTests(unittest.TestCase):
    def setUp(self):
        self.state = main.State(':memory:')
        self.env = patch.dict(os.environ, {"GMAIL_USER": "u", "GMAIL_APP_PASSWORD": "p"})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.state.db.close()

    def test_all_mail_found_by_flag(self):
        self.assertEqual(main.all_mail_folder(FakeImap()), '"[Gmail]/All Mail"')

    def deliver_ok(self, rid, mid):
        self.state.db.execute("INSERT INTO jobs(id,subject,status) VALUES (?,?,'done')", (rid, 'חברה-עסקה'))
        self.state.db.execute("INSERT INTO timing(id,received) VALUES (?,?)", (rid, time.time()))
        self.state.db.execute("INSERT INTO job_mail VALUES (?,?)", (rid, mid))
        self.state.db.execute("INSERT INTO outbox(id,text) VALUES (?,?)", (rid, 'התראה'))
        self.state.db.commit()
        ok = Mock(status_code=200)
        ok.json.return_value = {"ok": True}
        with patch.object(main.requests, 'post', return_value=ok):
            main.deliver(self.state, 't', 'c')

    def test_material_alert_moves_its_mail_to_trash(self):
        self.deliver_ok('1', '<abc@mailtase.co.il>')
        fake = FakeImap()
        with patch.object(main.imaplib, 'IMAP4_SSL', return_value=fake):
            main.trash_sent_mail(self.state)
        self.assertEqual(fake.selected, [('"[Gmail]/All Mail"', False)])
        self.assertEqual(fake.stored, [("55", "+X-GM-LABELS", "(\\Trash)")])
        self.assertIn('"<abc@mailtase.co.il>"', fake.search_args)
        self.assertIn('"' + main.SENDER + '"', fake.search_args)
        self.assertEqual(self.state.db.execute("SELECT status FROM trash").fetchone()[0], 'trashed')

    def test_early_alert_keeps_mail(self):
        self.state.db.execute("INSERT INTO jobs(id,subject) VALUES ('2','חברה-דוח רבעון 3')")
        self.state.db.execute("INSERT INTO timing(id,received) VALUES ('2',?)", (time.time(),))
        self.state.db.execute("INSERT INTO job_mail VALUES ('2','<x@y>')")
        self.state.db.execute("INSERT INTO outbox(id,text) VALUES ('early:2','מספרים')")
        self.state.db.commit()
        ok = Mock(status_code=200)
        ok.json.return_value = {"ok": True}
        with patch.object(main.requests, 'post', return_value=ok):
            main.deliver(self.state, 't', 'c')
        self.assertEqual(self.state.db.execute("SELECT COUNT(*) FROM trash").fetchone()[0], 0)

    def test_mail_with_unfinished_report_waits(self):
        self.deliver_ok('3', '<m@y>')
        self.state.db.execute("INSERT INTO jobs(id,status) VALUES ('4','pending')")
        self.state.db.execute("INSERT INTO job_mail VALUES ('4','<m@y>')")
        self.state.db.commit()
        with patch.object(main.imaplib, 'IMAP4_SSL', side_effect=AssertionError('no IMAP needed')):
            main.trash_sent_mail(self.state)
        self.assertEqual(self.state.db.execute("SELECT status FROM trash").fetchone()[0], 'pending')

    def test_not_found_or_ambiguous_never_stores(self):
        self.deliver_ok('5', '<n@y>')
        fake = FakeImap(found=(b"1", b"2"))
        with patch.object(main.imaplib, 'IMAP4_SSL', return_value=fake):
            main.trash_sent_mail(self.state)
        self.assertEqual(fake.stored, [])
        self.assertEqual(self.state.db.execute("SELECT status FROM trash").fetchone()[0], 'ambiguous')

    def test_unsafe_message_id_skipped(self):
        self.deliver_ok('6', '<a"b@y>')
        with patch.object(main.imaplib, 'IMAP4_SSL', return_value=FakeImap()) as imap:
            main.trash_sent_mail(self.state)
        self.assertEqual(self.state.db.execute("SELECT status FROM trash").fetchone()[0], 'skipped_unsafe_id')

    def test_disabled_by_env(self):
        with patch.dict(os.environ, {"TRASH_SENT_MAYA_MAIL": "0"}):
            self.deliver_ok('7', '<z@y>')
        self.assertEqual(self.state.db.execute("SELECT COUNT(*) FROM trash").fetchone()[0], 0)


class FolderSwitchTests(unittest.TestCase):
    def test_switch_to_all_mail_rescans_recent_without_error(self):
        state = main.State(':memory:')
        state.set('cursor', '120000')        # cursor and validity from the Inbox
        state.set('uidvalidity', '1')
        fake = FakeImap(found=(b"700", b"701"))
        with patch.dict(os.environ, {"GMAIL_USER": "u", "GMAIL_APP_PASSWORD": "p", "GMAIL_FOLDER": "ALL"}), \
                patch.object(main.imaplib, 'IMAP4_SSL', return_value=fake), \
                patch.object(fake, 'uid', side_effect=[("OK", [b"700 701"]), ("OK", [b""])]):
            main.scan(state)
        self.assertEqual(fake.selected, [('"[Gmail]/All Mail"', True)])   # scanning stays read-only
        self.assertEqual(state.get('folder'), '"[Gmail]/All Mail"')
        self.assertEqual(state.get('uidvalidity'), '999')
        self.assertEqual(state.get('cursor'), '699')
        state.db.close()


if __name__ == '__main__':
    unittest.main()
