import unittest
from unittest import mock
import requests
import main


class R:
    def __init__(self, status, body, kind="application/json; charset=utf-8"):
        self.status_code, self._body, self.headers = status, body, {"Content-Type": kind}
    def json(self):
        return self._body


class ProbeTests(unittest.TestCase):
    def test_ok_list(self):
        with mock.patch.object(main.requests, "post", return_value=R(200, [{"id": 5, "publishDate": "2026-12-27T10:04"}])):
            res = main.maya_list_probe()
        self.assertTrue(res["ok"]); self.assertEqual(res["newest_id"], 5)

    def test_blocked(self):
        with mock.patch.object(main.requests, "post", return_value=R(403, None, "text/html")):
            res = main.maya_list_probe()
        self.assertFalse(res["ok"]); self.assertEqual(res["status"], 403)

    def test_network_error(self):
        with mock.patch.object(main.requests, "post", side_effect=requests.ConnectionError()):
            self.assertEqual(main.maya_list_probe()["error"], "ConnectionError")


if __name__ == "__main__":
    unittest.main()
