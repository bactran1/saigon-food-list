import json
import re
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import app  # noqa: E402


class VersionTests(unittest.TestCase):

    def test_commit_from_loose_ref(self):
        with tempfile.TemporaryDirectory() as tmp:
            git = Path(tmp) / ".git"
            (git / "refs" / "heads").mkdir(parents=True)
            (git / "HEAD").write_text("ref: refs/heads/main\n")
            (git / "refs" / "heads" / "main").write_text("a" * 40 + "\n")
            self.assertEqual(app.git_commit(Path(tmp)), "aaaaaaa")

    def test_commit_from_packed_refs(self):
        with tempfile.TemporaryDirectory() as tmp:
            git = Path(tmp) / ".git"
            git.mkdir()
            (git / "HEAD").write_text("ref: refs/heads/main\n")
            (git / "packed-refs").write_text(
                "# pack-refs with: peeled fully-peeled sorted\n"
                + "b" * 40 + " refs/remotes/origin/main\n"
                + "c" * 40 + " refs/heads/main\n")
            self.assertEqual(app.git_commit(Path(tmp)), "ccccccc")

    def test_commit_from_detached_head(self):
        with tempfile.TemporaryDirectory() as tmp:
            git = Path(tmp) / ".git"
            git.mkdir()
            (git / "HEAD").write_text("d" * 40 + "\n")
            self.assertEqual(app.git_commit(Path(tmp)), "ddddddd")

    def test_no_git_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(app.git_commit(Path(tmp)), "")

    def test_unresolvable_ref(self):
        with tempfile.TemporaryDirectory() as tmp:
            git = Path(tmp) / ".git"
            git.mkdir()
            (git / "HEAD").write_text("ref: refs/heads/missing\n")
            self.assertEqual(app.git_commit(Path(tmp)), "")

    def test_label_strips_unsafe_characters(self):
        self.assertEqual(app.label('1.0.0<script>"'), "1.0.0script")
        self.assertEqual(len(app.label("x" * 100)), 40)

    def test_version_file_is_semver(self):
        text = (ROOT / "VERSION").read_text().strip()
        self.assertRegex(text, r"^\d+\.\d+\.\d+$")
        self.assertIsNotNone(re.fullmatch(r"\d+\.\d+\.\d+", text))
        self.assertEqual(app.VERSION, text)

    def test_health_reports_version_and_commit(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/health"
            with urllib.request.urlopen(url, timeout=5) as response:
                body = json.loads(response.read())
            self.assertEqual(body, {"ok": True, "version": app.VERSION,
                                    "commit": app.COMMIT, "lookup": app.LOOKUP_ENABLED})
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()