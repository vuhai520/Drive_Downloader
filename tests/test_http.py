import http.client
import json
import threading
import unittest
from unittest.mock import patch

from app import Dashboard


class LocalServer(unittest.TestCase):
    def setUp(self):
        with patch.dict("os.environ", {"DRIVE_CLIENT_JSON": "", "DRIVE_API_KEY": ""}):
            self.s = Dashboard(0)
        self.addCleanup(self.s.server_close)
        threading.Thread(target=self.s.serve_forever, kwargs={"poll_interval": 0.04}, daemon=True).start()
        self.addCleanup(self.s.shutdown)

    def request(self, path, method="GET", body=None, **custom):
        s = self.s
        headers = {
            "Host": s.host,
            "X-DMD-Session": s.nonce,
            "Origin": s.base,
            "Content-Type": "application/json",
            **custom,
        }
        conn = http.client.HTTPConnection("127.0.0.1", s.server_port, timeout=5)
        try:
            conn.request(method, path, None if body is None else json.dumps(body), headers)
            response = conn.getresponse()
            self.assertIsNone(response.getheader("Access-Control-Allow-Origin"))
            return response.status, response.read()
        finally:
            conn.close()

    def test_reject_foreign_host_origin_nonce(self):
        self.assertEqual(self.s.server_address[0], "127.0.0.1")
        self.assertEqual(self.request("/", Host="other.invalid")[0], 403)
        self.assertEqual(self.request("/api/queue/status", **{"X-DMD-Session": "wrong"})[0], 403)
        self.assertEqual(self.request("/api/queue/clear", "POST", {}, Origin="https://example.org")[0], 403)
        self.assertEqual(self.request("/api/queue/add", "OPTIONS")[0], 403)
        self.assertEqual(self.request("/web/../app.py")[0], 404)

    def test_limit_and_malformed(self):
        self.assertEqual(self.request("/api/queue/add", "POST", ["item"])[0], 400)
        self.assertEqual(self.request("/api/queue/add", "POST", {"urls": "a" * 132000})[0], 413)
        self.assertEqual(self.request("/api/queue/add", "POST", {"urls": "abc"})[0], 400)

    def test_add_cancel_retry_clear(self):
        def post(action, obj):
            code, raw = self.request("/api/" + action, "POST", obj)
            self.assertEqual(code, 200, raw)
            return json.loads(raw)

        fake = "t" * 31
        post("auth/key", {"key": fake})
        items = post("queue/add", {"urls": ["a" * 24, "b" * 24], "threads": 5, "preferred_quality": "720p"})
        self.assertEqual(len(items["ids"]), 2)
        post("queue/cancel", {"id": items["ids"][1]})
        code, data = self.request("/api/queue/status")
        self.assertEqual(code, 200)
        self.assertNotIn(fake.encode(), data)
        rows = json.loads(data)["queue"]
        self.assertEqual([x["status"] for x in rows], ["waiting", "cancelled"])
        self.assertEqual(rows[0]["threads"], 5)
        self.assertEqual(rows[0]["preferred_quality"], "720p")
        post("queue/retry", {"id": items["ids"][1]})
        post("queue/cancel", {})
        post("queue/clear", {})
        self.assertFalse(self.s.jobs.items)
        post("auth/clear", {})
        self.assertFalse(self.s.auth.info()["public"])

    def test_no_remote_assets(self):
        for path in ("/", "/style.css", "/dashboard.js", "/logo.svg"):
            status, data = self.request(path)
            self.assertEqual(status, 200)
            self.assertNotIn(b"innerHTML", data)
            self.assertNotIn(b"https://", data)
