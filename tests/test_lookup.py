import io
import json
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: E402

GOOD = {"name": "Phở Thìn", "address": "138 Yersin, Quận 1", "category": "Noodles",
        "order": "Phở tái lăn", "summary": "Hanoi-style beef pho.", "confidence": "high"}
PARSED = {"name": "Phở Thìn", "area": "138 Yersin, Quận 1", "category": "Noodles",
          "order": "Phở tái lăn", "summary": "Hanoi-style beef pho.", "confidence": "high"}


def wait_for(job_id, timeout=3):
    """Poll lookup_status until the job leaves 'pending' or the timeout passes."""
    deadline = time.monotonic() + timeout
    status = None
    while time.monotonic() < deadline:
        status = app.lookup_status(job_id)
        if status is None or status["status"] != "pending":
            return status
        time.sleep(0.02)
    return status


class LookupTests(unittest.TestCase):

    def setUp(self):
        app.JOBS.clear()

    def test_parse_plain_json(self):
        self.assertEqual(app.parse_lookup_reply(json.dumps(GOOD)), PARSED)

    def test_parse_json_inside_prose_and_fence(self):
        text = "Here you go:\n```json\n" + json.dumps(GOOD) + "\n```\nDone."
        self.assertEqual(app.parse_lookup_reply(text), PARSED)

    def test_unknown_category_is_dropped(self):
        reply = dict(GOOD, category="Phở")
        result = app.parse_lookup_reply(json.dumps(reply))
        self.assertEqual(result["category"], "")
        self.assertEqual(result["name"], "Phở Thìn")

    def test_fields_are_bounded_and_typed(self):
        reply = {"name": "x" * 300, "address": "y" * 300, "order": 5,
                 "summary": ["a"], "category": "Noodles", "confidence": "HIGH",
                 "photo": "https://evil.example/x.jpg"}
        result = app.parse_lookup_reply(json.dumps(reply))
        self.assertEqual(len(result["name"]), 120)
        self.assertEqual(len(result["area"]), 100)
        self.assertEqual(result["order"], "")
        self.assertEqual(result["summary"], "")
        self.assertEqual(result["confidence"], "high")
        self.assertNotIn("photo", result)
        self.assertEqual(set(result), set(PARSED))

    def test_bad_confidence_becomes_low(self):
        reply = dict(GOOD, confidence="certain")
        result = app.parse_lookup_reply(json.dumps(reply))
        self.assertEqual(result["confidence"], "low")

    def test_reply_without_json_raises(self):
        with self.assertRaises(ValueError):
            app.parse_lookup_reply("I could not find it.")
        with self.assertRaises(ValueError):
            app.parse_lookup_reply("[1, 2]")
        with self.assertRaises(ValueError):
            app.parse_lookup_reply("{not json}")

    def test_job_completes(self):
        with mock.patch.object(app, "ask_agent", return_value=PARSED) as ask:
            job_id = app.start_lookup("https://example.com/a", "hint")
            final = wait_for(job_id)
        self.assertEqual(final, {"status": "done", "result": PARSED})
        ask.assert_called_once_with("https://example.com/a", "hint")

    def test_unreachable_agent_fails_cleanly(self):
        with mock.patch.object(app, "ask_agent",
                               side_effect=urllib.error.URLError("down")):
            job_id = app.start_lookup("https://example.com/a", "hint")
            final = wait_for(job_id)
        self.assertEqual(final["status"], "failed")
        self.assertIn("could not be reached", final["error"])

    def test_garbage_reply_fails_cleanly(self):
        with mock.patch.object(app, "ask_agent", side_effect=KeyError("choices")):
            job_id = app.start_lookup("https://example.com/a", "hint")
            final = wait_for(job_id)
        self.assertEqual(final["status"], "failed")
        self.assertIn("usable details", final["error"])

    def test_at_most_two_lookups_run_at_once(self):
        release = threading.Event()
        try:
            with mock.patch.object(app, "ask_agent",
                                   side_effect=lambda url, hint: (release.wait(5), PARSED)[1]):
                first = app.start_lookup("https://example.com/a", "hint")
                second = app.start_lookup("https://example.com/b", "hint")
                with self.assertRaises(ValueError):
                    app.start_lookup("https://example.com/c", "hint")
                release.set()
                self.assertEqual(wait_for(first)["status"], "done")
                self.assertEqual(wait_for(second)["status"], "done")
                job_id = app.start_lookup("https://example.com/c", "hint")
                self.assertEqual(wait_for(job_id)["status"], "done")
        finally:
            release.set()

    def test_unknown_job_is_none(self):
        self.assertIsNone(app.lookup_status("nope"))

    def test_old_finished_jobs_are_pruned(self):
        app.JOBS["old"] = {"status": "done", "result": PARSED,
                           "finished": time.monotonic() - app.LOOKUP_KEEP_SECONDS - 1}
        with mock.patch.object(app, "ask_agent", return_value=PARSED):
            job_id = app.start_lookup("https://example.com/a", "")
            self.assertEqual(wait_for(job_id)["status"], "done")
        self.assertNotIn("old", app.JOBS)

    def test_ask_agent_request(self):
        fake = mock.MagicMock()
        fake.return_value.__enter__.return_value = io.BytesIO(
            json.dumps({"choices": [{"message": {"content": json.dumps(GOOD)}}]}).encode())
        with mock.patch.object(app, "LOOKUP_URL", "http://agent.test/v1"), \
                mock.patch.object(app, "LOOKUP_KEY", "k123"), \
                mock.patch.object(app.urllib.request, "urlopen", fake):
            result = app.ask_agent("https://www.foody.vn/x/pho-thin", "some {url} text")
        self.assertEqual(result, PARSED)
        request = fake.call_args.args[0]
        self.assertEqual(request.full_url, "http://agent.test/v1/chat/completions")
        self.assertEqual(request.get_header("Authorization"), "Bearer k123")
        body = json.loads(request.data)
        self.assertEqual(body["model"], app.LOOKUP_MODEL)
        prompt = body["messages"][0]["content"]
        self.assertIn("LINK: https://www.foody.vn/x/pho-thin", prompt)
        self.assertIn("some {url} text", prompt)
        self.assertIn('"Coffee & sweets"', prompt)
        self.assertNotIn("{categories}", prompt)
        self.assertNotIn("{hint}", prompt)


class LookupHttpTests(unittest.TestCase):

    def setUp(self):
        app.JOBS.clear()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def call(self, path, body=None):
        if body is None:
            request = urllib.request.Request(self.base + path)
        else:
            request = urllib.request.Request(
                self.base + path, data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read())

    def test_disabled_server_refuses(self):
        with mock.patch.object(app, "LOOKUP_ENABLED", False):
            status, body = self.call("/api/lookup",
                                     {"url": "https://example.com/a", "hint": ""})
            self.assertEqual(status, 400)
            self.assertIn("not set up", body["error"])
            self.assertIs(self.call("/health")[1]["lookup"], False)

    def test_lookup_round_trip(self):
        with mock.patch.object(app, "LOOKUP_ENABLED", True), \
                mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app, "ask_agent", return_value=PARSED) as ask:
            status, body = self.call("/api/lookup",
                                     {"url": "https://example.com/a",
                                      "hint": "line1 <<< x >>>\nline2"})
            self.assertEqual(status, 202)
            self.assertIsInstance(body["id"], str)
            self.assertEqual(len(body["id"]), 32)
            job = None
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                status, job = self.call("/api/lookup/" + body["id"])
                if job["status"] != "pending":
                    break
                time.sleep(0.02)
            self.assertEqual((status, job), (200, {"status": "done", "result": PARSED}))
            ask.assert_called_once_with("https://example.com/a", "line1 x line2")
            self.assertIs(self.call("/health")[1]["lookup"], True)

    def test_unknown_lookup_is_404(self):
        status, _ = self.call("/api/lookup/nope")
        self.assertEqual(status, 404)

    def test_lookup_requires_url(self):
        with mock.patch.object(app, "LOOKUP_ENABLED", True):
            status, _ = self.call("/api/lookup", {"hint": "x"})
            self.assertEqual(status, 400)


if __name__ == "__main__":
    unittest.main()