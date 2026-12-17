import hashlib
import io
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"j" * 20000
PNG = b"\x89PNG\r\n\x1a\n" + b"p" * 20000
GIF = b"GIF89a" + b"g" * 20000
WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"w" * 20000


def opening(data):
    """A stand-in for app.OPENER.open that yields `data`."""
    fake = mock.MagicMock()
    fake.return_value.__enter__.return_value = io.BytesIO(data)
    return fake


class TempData(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name, value in (("DB", self.root / "trip.sqlite3"),
                            ("PHOTOS", self.root / "photos")):
            patcher = mock.patch.object(app, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        app.init()
        app.PHOTO_PENDING.clear()
        while True:
            try:
                app.PHOTO_QUEUE.get_nowait()
            except app.queue.Empty:
                break

    def add_place(self, place_id, **fields):
        place = {"id": place_id, "name": "Test", "area": "D1", **fields}
        with app.connect() as db:
            db.execute("INSERT INTO custom VALUES (?, ?)", (place_id, json.dumps(place)))

    def stored(self, place_id):
        with app.connect() as db:
            row = db.execute("SELECT data FROM custom WHERE id = ?", (place_id,)).fetchone()
        return json.loads(row[0])


class PhotoTests(TempData):
    def test_sniff_photo(self):
        self.assertEqual(app.sniff_photo(JPEG), "jpg")
        self.assertEqual(app.sniff_photo(PNG), "png")
        self.assertEqual(app.sniff_photo(GIF), "gif")
        self.assertEqual(app.sniff_photo(WEBP), "webp")
        self.assertEqual(app.sniff_photo(b"<html>" + b"x" * 20000), "")
        self.assertEqual(app.sniff_photo(b""), "")

    def test_download_keeps_a_copy(self):
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app.OPENER, "open", opening(JPEG)) as fake:
            result = app.download_photo("https://cdn.example/a.jpg")
        name = hashlib.sha256(JPEG).hexdigest()[:24] + ".jpg"
        self.assertEqual(result, "/photos/" + name)
        self.assertEqual((app.PHOTOS / name).read_bytes(), JPEG)
        self.assertIsNotNone(app.PHOTO_NAME.fullmatch(name))
        self.assertEqual(fake.call_args.args[0].get_header("User-agent"), app.PREVIEW_UA)
        self.assertEqual([p for p in app.PHOTOS.iterdir() if p.name.endswith(".part")], [])

    def test_same_picture_twice_is_one_file(self):
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app.OPENER, "open",
                                  side_effect=lambda *a, **k: opening(JPEG)(*a, **k)):
            first = app.download_photo("https://cdn.example/a.jpg")
            second = app.download_photo("https://other.example/b.jpg")
        self.assertEqual(first, second)
        self.assertEqual(list(app.PHOTOS.iterdir()), [app.PHOTOS / first[len("/photos/"):]])

    def test_each_format_gets_its_extension(self):
        for data, suffix in ((WEBP, ".webp"), (JPEG, ".jpg")):
            with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                    mock.patch.object(app.OPENER, "open", opening(data)):
                result = app.download_photo("https://cdn.example/a")
            self.assertTrue(result.endswith(suffix), result)
        for data, suffix in ((PNG, ".png"), (GIF, ".gif")):
            with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                    mock.patch.object(app.OPENER, "open", opening(data)):
                result = app.download_photo("https://cdn.example/a", any_format=True)
            self.assertTrue(result.endswith(suffix), result)
        before = sorted(p.name for p in app.PHOTOS.iterdir())
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app.OPENER, "open", opening(PNG)):
            self.assertEqual(app.download_photo("https://cdn.example/a"), "")
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app.OPENER, "open", opening(GIF)):
            self.assertEqual(app.download_photo("https://cdn.example/a"), "")
        self.assertEqual(sorted(p.name for p in app.PHOTOS.iterdir()), before)

    def test_download_rejects_non_photos(self):
        with mock.patch.object(app, "public_url", side_effect=lambda u: u):
            with mock.patch.object(app.OPENER, "open",
                                   opening(b"\xff\xd8\xff" + b"x" * 100)):
                self.assertEqual(app.download_photo("https://cdn.example/tiny.jpg"), "")
            with mock.patch.object(app.OPENER, "open",
                                   opening(b"<html>" + b"x" * 20000)):
                self.assertEqual(app.download_photo("https://cdn.example/page.jpg"), "")
            with mock.patch.object(app, "MAX_PHOTO_BYTES", 30000), \
                    mock.patch.object(app.OPENER, "open",
                                      opening(b"\xff\xd8\xff" + b"x" * 40000)):
                self.assertEqual(app.download_photo("https://cdn.example/big.jpg"), "")
        self.assertFalse(app.PHOTOS.exists() and list(app.PHOTOS.iterdir()))

    def test_logos_and_map_tiles_are_not_fetched(self):
        with mock.patch.object(app.OPENER, "open", opening(JPEG)) as fake:
            for url in ("https://x.example/assets/logo.png",
                        "https://maps.google.com/maps/api/staticmap?center=1,2",
                        "https://x.example/img/Avatar_1.jpg"):
                self.assertEqual(app.download_photo(url), "")
        fake.assert_not_called()

    def test_download_network_error(self):
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app.OPENER, "open",
                                  side_effect=urllib.error.URLError("down")):
            self.assertEqual(app.download_photo("https://cdn.example/a.jpg"), "")

    def test_download_refuses_private_address(self):
        with mock.patch.object(app.OPENER, "open", opening(JPEG)) as fake:
            self.assertEqual(app.download_photo("https://127.0.0.1/a.jpg"), "")
            self.assertEqual(app.download_photo("http://example.com/a.jpg"), "")
        fake.assert_not_called()

    def test_redirects_are_checked(self):
        handler = app.PublicRedirects()
        request = urllib.request.Request("https://example.com/a")
        with self.assertRaises(ValueError):
            handler.redirect_request(request, None, 302, "Found", {},
                                     "https://127.0.0.1/secret")
        with self.assertRaises(ValueError):
            handler.redirect_request(request, None, 302, "Found", {},
                                     "http://example.com/b")
        with mock.patch.object(app, "public_url", side_effect=lambda u: u):
            new = handler.redirect_request(request, None, 302, "Found", {},
                                           "https://example.org/b")
        self.assertEqual(new.full_url, "https://example.org/b")

    def test_page_photo(self):
        def page(head, final):
            return mock.patch.object(app, "fetch_html",
                                     return_value=("<html><head>" + head + "</head></html>", final))

        final = "https://site.example/post/1"
        with mock.patch.object(app, "public_url", side_effect=lambda u: u):
            with page('<meta property="og:image" content="https://cdn.example/a.jpg">', final):
                self.assertEqual(app.page_photo("https://site.example/post/1"),
                                 "https://cdn.example/a.jpg")
            with page('<meta property="og:image" content="/img/a.jpg">', final):
                self.assertEqual(app.page_photo("https://site.example/post/1"),
                                 "https://site.example/img/a.jpg")
            with page('<meta property="og:image" content="//cdn.example/a.jpg">', final):
                self.assertEqual(app.page_photo("https://site.example/post/1"),
                                 "https://cdn.example/a.jpg")
            with page('<meta name="twitter:image" content="https://cdn.example/t.jpg">', final):
                self.assertEqual(app.page_photo("https://site.example/post/1"),
                                 "https://cdn.example/t.jpg")
            with page('<title>x</title>', final):
                self.assertEqual(app.page_photo("https://site.example/post/1"), "")
            with mock.patch.object(app, "fetch_html",
                                   side_effect=app.Unreadable("refused")):
                self.assertEqual(app.page_photo("https://site.example/post/1"), "")

    def test_page_photo_ignores_google_maps(self):
        head = ('<meta property="og:image" '
                'content="https://maps.google.com/maps/api/staticmap?center=1,2">')
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app, "fetch_html",
                                  return_value=("<html><head>" + head + "</head></html>",
                                                "https://www.google.com/maps/place/"
                                                "Secret+Garden+Restaurant/data=x")):
            self.assertEqual(app.page_photo("https://maps.app.goo.gl/AbC"), "")

    def test_photo_pages_off_without_agent(self):
        with mock.patch.object(app, "LOOKUP_ENABLED", False), \
                mock.patch.object(app, "agent_reply") as reply:
            self.assertEqual(app.photo_pages({"name": "x", "area": "y"}), [])
            reply.assert_not_called()

    def test_photo_pages_filters_the_reply(self):
        with mock.patch.object(app, "LOOKUP_ENABLED", True), \
                mock.patch.object(app, "agent_reply",
                                  return_value='Sure:\n{"pages": ["https://a.example/1", '
                                               '"http://b.example/2", 5, "https://c.example/3"]}') as reply:
            result = app.photo_pages({"name": "Phở Thìn", "area": "138 Yersin"})
        self.assertEqual(result, ["https://a.example/1", "https://c.example/3"])
        prompt = reply.call_args.args[0]
        self.assertIn("PLACE: Phở Thìn", prompt)
        self.assertIn("ADDRESS: 138 Yersin", prompt)
        self.assertNotIn("{name}", prompt)
        self.assertNotIn("{area}", prompt)

    def test_photo_pages_caps_and_survives_bad_replies(self):
        with mock.patch.object(app, "LOOKUP_ENABLED", True):
            eight = json.dumps({"pages": ["https://x.example/%d" % i for i in range(8)]})
            with mock.patch.object(app, "agent_reply", return_value=eight):
                self.assertEqual(len(app.photo_pages({"name": "n", "area": "a"})), 6)
            for reply_text in ("I found nothing.", '{"pages": "x"}', '{"other": 1}'):
                with mock.patch.object(app, "agent_reply", return_value=reply_text):
                    self.assertEqual(app.photo_pages({"name": "n", "area": "a"}), [])
            with mock.patch.object(app, "agent_reply",
                                   side_effect=urllib.error.URLError("down")):
                self.assertEqual(app.photo_pages({"name": "n", "area": "a"}), [])

    def test_find_photos_order_and_credit(self):
        place = {"name": "n", "area": "a", "source": "https://src.example/p",
                 "photo": "https://img.example/user.jpg"}
        with mock.patch.object(app, "page_photo",
                               side_effect=lambda u: "https://og.example/"
                               + u.rsplit("/", 1)[1] + ".jpg") as pages_mock, \
                mock.patch.object(app, "photo_pages",
                                  return_value=["https://src.example/p",
                                                "https://blog.example/b",
                                                "https://ig.example/c"]), \
                mock.patch.object(app, "download_photo",
                                  side_effect=lambda u, any_format=False: "/photos/"
                                  + u.rsplit("/", 1)[1]) as download:
            result = app.find_photos(place)
        self.assertEqual(result, [
            {"url": "/photos/user.jpg", "credit": "https://src.example/p"},
            {"url": "/photos/p.jpg", "credit": "https://src.example/p"},
            {"url": "/photos/b.jpg", "credit": "https://blog.example/b"},
            {"url": "/photos/c.jpg", "credit": "https://ig.example/c"}])
        self.assertEqual(pages_mock.call_count, 3)
        calls = download.call_args_list
        self.assertEqual(calls[0].args, ("https://img.example/user.jpg", True))
        for call in calls[1:]:
            self.assertEqual(call.args[1], False)

    def test_find_photos_drops_duplicates_and_failures(self):
        place = {"name": "n", "area": "a"}
        pages = ["https://a.example/1", "https://a.example/2", "https://a.example/3"]
        with mock.patch.object(app, "photo_pages", return_value=pages), \
                mock.patch.object(app, "page_photo",
                                  return_value="https://og.example/x.jpg"), \
                mock.patch.object(app, "download_photo",
                                  return_value="/photos/same.jpg"):
            self.assertEqual(len(app.find_photos(place)), 1)
        with mock.patch.object(app, "photo_pages", return_value=pages), \
                mock.patch.object(app, "page_photo",
                                  return_value="https://og.example/x.jpg"), \
                mock.patch.object(app, "download_photo", return_value=""):
            self.assertEqual(app.find_photos(place), [])
        with mock.patch.object(app, "photo_pages", return_value=pages), \
                mock.patch.object(app, "page_photo", return_value=""), \
                mock.patch.object(app, "download_photo") as download:
            self.assertEqual(app.find_photos(place), [])
            download.assert_not_called()

    def test_find_photos_stops_at_the_limit(self):
        place = {"name": "n", "area": "a"}
        pages = ["https://p.example/%d" % i for i in range(1, 7)]
        with mock.patch.object(app, "photo_pages", return_value=pages), \
                mock.patch.object(app, "page_photo",
                                  side_effect=lambda u: u + ".jpg") as og_mock, \
                mock.patch.object(app, "download_photo",
                                  side_effect=lambda u, any_format=False: "/photos/"
                                  + u.rsplit("/", 1)[1]):
            result = app.find_photos(place)
        self.assertEqual(len(result), app.MAX_PHOTOS)
        self.assertEqual(og_mock.call_count, app.MAX_PHOTOS)

    def test_find_photos_nothing_to_go_on(self):
        place = {"name": "n", "area": "a", "source": "", "photo": ""}
        with mock.patch.object(app, "photo_pages", return_value=[]):
            self.assertEqual(app.find_photos(place), [])

    def test_profile_page(self):
        for url in ("https://www.facebook.com/shioyavietnam",
                    "https://www.facebook.com/100087578286866",
                    "https://www.facebook.com/p/Secret-Garden-100063/",
                    "https://www.instagram.com/shioya.vietnam/",
                    "https://www.instagram.com/shioya.vietnam",
                    "https://www.tiktok.com/@ansapsaigon",
                    "https://www.threads.com/@ansapsaigon"):
            self.assertTrue(app.profile_page(url), url)
        for url in ("https://www.instagram.com/p/DfzotFWHbvu/",
                    "https://www.instagram.com/reel/Df9G448ptPw",
                    "https://www.instagram.com/reel/Df9G448ptPw/?x=1",
                    "https://www.facebook.com/TheLoop.Official/posts/abc/5995419113816555/",
                    "https://www.facebook.com/photo/?fbid=123",
                    "https://m.facebook.com/story.php?story_fbid=1&id=2",
                    "https://www.tiktok.com/@bbrianle/video/7643846876055276813",
                    "https://phothinviet.vn/gioi-thieu",
                    "https://notfacebook.com/shioyavietnam"):
            self.assertFalse(app.profile_page(url), url)

    def test_page_photo_skips_profiles_without_reading_them(self):
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app, "fetch_html") as fetch:
            self.assertEqual(app.page_photo("https://www.facebook.com/shioyavietnam"), "")
        fetch.assert_not_called()

    def test_page_photo_skips_a_redirect_to_a_profile(self):
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app, "fetch_html",
                                  return_value=('<html><head><meta property="og:image" '
                                                'content="https://cdn.example/a.jpg">'
                                                '</head></html>',
                                                "https://www.instagram.com/shioya.vietnam/")):
            self.assertEqual(app.page_photo("https://short.example/x"), "")

    def test_find_photos_asks_again_when_nothing_found(self):
        place = {"name": "n", "area": "a", "source": "", "photo": ""}
        with mock.patch.object(app, "photo_pages",
                               side_effect=[["https://a.example/1"],
                                            ["https://a.example/1", "https://b.example/2"]]) as pages_mock, \
                mock.patch.object(app, "page_photo",
                                  side_effect=lambda u: "" if u.endswith("/1")
                                  else "https://og.example/2.jpg") as og_mock, \
                mock.patch.object(app, "download_photo",
                                  side_effect=lambda u, any_format=False: "/photos/2.jpg"):
            result = app.find_photos(place)
        self.assertEqual(result, [{"url": "/photos/2.jpg", "credit": "https://b.example/2"}])
        self.assertEqual(pages_mock.call_count, 2)
        self.assertEqual(og_mock.call_count, 2)

    def test_find_photos_asks_only_once_when_it_worked(self):
        place = {"name": "n", "area": "a"}
        with mock.patch.object(app, "photo_pages",
                               return_value=["https://a.example/1"]) as pages_mock, \
                mock.patch.object(app, "page_photo",
                                  return_value="https://og.example/1.jpg"), \
                mock.patch.object(app, "download_photo",
                                  side_effect=lambda u, any_format=False: "/photos/1.jpg"):
            result = app.find_photos(place)
        self.assertEqual(result, [{"url": "/photos/1.jpg", "credit": "https://a.example/1"}])
        self.assertEqual(pages_mock.call_count, 1)

    def test_find_photos_gives_up_after_two_asks(self):
        place = {"name": "n", "area": "a", "source": "", "photo": ""}
        with mock.patch.object(app, "photo_pages", return_value=[]) as pages_mock:
            self.assertEqual(app.find_photos(place), [])
        self.assertEqual(pages_mock.call_count, 2)

    def test_store_photos_saves_on_the_spot(self):
        self.add_place("p1", source="https://src.example/p",
                       photo="https://img.example/user.jpg", order="pho")
        found = [{"url": "/photos/a.jpg", "credit": "https://src.example/p"},
                 {"url": "/photos/b.jpg", "credit": "https://blog.example/b"}]
        with mock.patch.object(app, "find_photos", return_value=found):
            app.store_photos("p1")
        stored = self.stored("p1")
        self.assertEqual(stored["photo"], "/photos/a.jpg")
        self.assertEqual(stored["credit"], "https://src.example/p")
        self.assertEqual(stored["photos"],
                         [{"url": "/photos/b.jpg", "credit": "https://blog.example/b"}])
        self.assertEqual(stored["order"], "pho")
        self.assertEqual(stored["name"], "Test")

    def test_store_photos_leaves_spot_alone_when_nothing_found(self):
        self.add_place("p1", photo="https://img.example/user.jpg")
        with mock.patch.object(app, "find_photos", return_value=[]):
            app.store_photos("p1")
        stored = self.stored("p1")
        self.assertEqual(stored["photo"], "https://img.example/user.jpg")
        self.assertNotIn("photos", stored)

    def test_store_photos_unknown_spot(self):
        with mock.patch.object(app, "find_photos") as find:
            app.store_photos("missing")
        find.assert_not_called()

    def test_queue_photos_once_per_spot(self):
        app.queue_photos("a")
        app.queue_photos("a")
        app.queue_photos("b")
        self.assertEqual(app.PHOTO_QUEUE.qsize(), 2)
        self.assertEqual(app.PHOTO_PENDING, {"a", "b"})

    def test_photo_step_handles_one_spot(self):
        with mock.patch.object(app, "store_photos") as store:
            app.queue_photos("a")
            app.photo_step()
        store.assert_called_once_with("a")
        self.assertNotIn("a", app.PHOTO_PENDING)

    def test_photo_step_survives_errors(self):
        with mock.patch.object(app, "store_photos",
                               side_effect=RuntimeError("boom")), \
                mock.patch.object(app.traceback, "print_exc") as printed:
            app.queue_photos("a")
            app.photo_step()
        self.assertEqual(app.PHOTO_PENDING, set())
        printed.assert_called_once()

    def test_queue_missing_photos(self):
        self.add_place("has", photo="/photos/" + "a" * 24 + ".jpg")
        self.add_place("remote", photo="https://img.example/x.jpg")
        self.add_place("none", photo="")
        self.add_place("nokey")
        app.queue_missing_photos()
        self.assertEqual(app.PHOTO_PENDING, {"remote", "none", "nokey"})


class PhotoHttpTests(TempData):
    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

        def stop_server():
            self.server.shutdown()
            self.server.server_close()

        self.addCleanup(stop_server)

    def get(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as err:
            return err.code, err.headers, err.read()

    def test_trip_lists_spots_still_finding_photos(self):
        status, _, body = self.get("/api/trip")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["finding_photos"], [])
        app.queue_photos("zz")
        app.queue_photos("aa")
        status, _, body = self.get("/api/trip")
        self.assertEqual(json.loads(body)["finding_photos"], ["aa", "zz"])

    def test_stored_photo_is_served(self):
        name = "a" * 24 + ".jpg"
        app.PHOTOS.mkdir(parents=True)
        (app.PHOTOS / name).write_bytes(JPEG)
        status, headers, body = self.get("/photos/" + name)
        self.assertEqual(status, 200)
        self.assertEqual(body, JPEG)
        self.assertEqual(headers["Content-Type"], "image/jpeg")
        self.assertIn("immutable", headers["Cache-Control"])

    def test_other_photo_paths_are_404(self):
        app.PHOTOS.mkdir(parents=True)
        (app.PHOTOS / "notes.txt").write_bytes(b"notes")
        for path in ("/photos/" + "b" * 24 + ".jpg",
                     "/photos/notes.txt",
                     "/photos/..%2Ftrip.sqlite3",
                     "/photos/../trip.sqlite3",
                     "/photos/"):
            status, _, _ = self.get(path)
            self.assertEqual(status, 404, path)

    def test_json_responses_are_still_not_cached(self):
        status, headers, _ = self.get("/api/trip")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertEqual(headers["Content-Type"], "application/json; charset=utf-8")

    def test_saving_a_spot_queues_photos(self):
        payload = json.dumps({"name": "Quan Test", "area": "D1", "category": "Other",
                              "order": "", "summary": "", "source": "",
                              "photo": ""}).encode()
        request = urllib.request.Request(self.base + "/api/places", data=payload,
                                         headers={"Content-Type": "application/json"})
        with mock.patch.object(app, "queue_photos") as queued:
            with urllib.request.urlopen(request, timeout=5) as response:
                status = response.status
                created = json.loads(response.read())
        self.assertEqual(status, 201)
        queued.assert_called_once_with(created["id"])


if __name__ == "__main__":
    unittest.main()