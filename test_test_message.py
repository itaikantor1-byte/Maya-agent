import os, unittest
from unittest import mock
import main


class Resp:
    status_code = 200
    def json(self):
        return {"ok": True}


class TestMessage(unittest.TestCase):
    def setUp(self):
        self.state = main.State(":memory:")

    def test_unset_sends_nothing(self):
        with mock.patch.dict(os.environ, {"TELEGRAM_TEST_MESSAGE": ""}), mock.patch.object(main.requests, "post") as post:
            self.assertIsNone(main.send_test_message(self.state, "t", "c"))
            post.assert_not_called()

    def test_sent_once_per_text(self):
        with mock.patch.dict(os.environ, {"TELEGRAM_TEST_MESSAGE": "שלום"}), \
                mock.patch.object(main.requests, "post", return_value=Resp()) as post:
            self.assertEqual(main.send_test_message(self.state, "t", "c"), "sent")
            self.assertEqual(main.send_test_message(self.state, "t", "c"), "already_sent")
            self.assertEqual(post.call_count, 1)
            self.assertIn("הודעת בדיקה", post.call_args.kwargs["json"]["text"])
        with mock.patch.dict(os.environ, {"TELEGRAM_TEST_MESSAGE": "שוב"}), \
                mock.patch.object(main.requests, "post", return_value=Resp()):
            self.assertEqual(main.send_test_message(self.state, "t", "c"), "sent")


if __name__ == "__main__":
    unittest.main()
