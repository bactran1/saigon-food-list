import hashlib
import io
import json
import struct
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


def jpeg(width, height, size=20000, marker=0xC0):
    """A JPEG header that declares width x height, padded to `size` bytes."""
    head = (b"\xff\xd8\xff\xe0" + (16).to_bytes(2, "big") + b"JFIF\x00" + b"\x00" * 9
            + bytes([0xFF, marker]) + (17).to_bytes(2, "big") + b"\x08"
            + struct.pack(">HH", height, width) + b"\x03" + b"\x00" * 9)
    return head + b"j" * (size - len(head))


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

    def test_page_pictures(self):
        def page(head, final):
            return mock.patch.object(app, "fetch_html",
                                     return_value=("<html><head>" + head + "</head></html>", final))

        final = "https://site.example/post/1"
        with mock.patch.object(app, "public_url", side_effect=lambda u: u):
            with page('<meta property="og:image" content="https://cdn.example/a.jpg">', final):
                self.assertEqual(app.page_pictures("https://site.example/post/1")[0],
                                 "https://cdn.example/a.jpg")
            with page('<meta property="og:image" content="/img/a.jpg">', final):
                self.assertEqual(app.page_pictures("https://site.example/post/1")[0],
                                 "https://site.example/img/a.jpg")
            with page('<meta property="og:image" content="//cdn.example/a.jpg">', final):
                self.assertEqual(app.page_pictures("https://site.example/post/1")[0],
                                 "https://cdn.example/a.jpg")
            with page('<meta name="twitter:image" content="https://cdn.example/t.jpg">', final):
                self.assertEqual(app.page_pictures("https://site.example/post/1")[0],
                                 "https://cdn.example/t.jpg")
            with page('<title>x</title>', final):
                self.assertEqual(app.page_pictures("https://site.example/post/1"), ("", []))
            with mock.patch.object(app, "fetch_html",
                                   side_effect=app.Unreadable("refused")):
                self.assertEqual(app.page_pictures("https://site.example/post/1"), ("", []))

    def test_page_pictures_ignores_google_maps(self):
        head = ('<meta property="og:image" '
                'content="https://maps.google.com/maps/api/staticmap?center=1,2">')
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app, "fetch_html",
                                  return_value=("<html><head>" + head + "</head></html>",
                                                "https://www.google.com/maps/place/"
                                                "Secret+Garden+Restaurant/data=x")):
            self.assertEqual(app.page_pictures("https://maps.app.goo.gl/AbC"), ("", []))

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
            twelve = json.dumps({"pages": ["https://x.example/%d" % i for i in range(12)]})
            with mock.patch.object(app, "agent_reply", return_value=twelve):
                self.assertEqual(len(app.photo_pages({"name": "n", "area": "a"})), 10)
            for reply_text in ("I found nothing.", '{"pages": "x"}', '{"other": 1}'):
                with mock.patch.object(app, "agent_reply", return_value=reply_text):
                    self.assertIsNone(app.photo_pages({"name": "n", "area": "a"}))
            with mock.patch.object(app, "agent_reply",
                                   side_effect=urllib.error.URLError("down")):
                self.assertIsNone(app.photo_pages({"name": "n", "area": "a"}))

    def test_find_photos_order_and_credit(self):
        place = {"name": "n", "area": "a", "source": "https://src.example/p",
                 "photo": "https://img.example/user.jpg"}
        with mock.patch.object(app, "page_pictures",
                               side_effect=lambda u: ("https://og.example/"
                                                      + u.rsplit("/", 1)[1] + ".jpg", []),
                               ) as pages_mock, \
                mock.patch.object(app, "photo_pages",
                                  return_value=["https://src.example/p",
                                                "https://blog.example/b",
                                                "https://ig.example/c"]), \
                mock.patch.object(app, "download_photo",
                                  side_effect=lambda u, any_format=False, min_side=0: "/photos/"
                                  + u.rsplit("/", 1)[1]) as download:
            result = app.find_photos(place)
        self.assertEqual(result, [
            {"url": "/photos/user.jpg", "credit": "https://src.example/p"},
            {"url": "/photos/p.jpg", "credit": "https://src.example/p"},
            {"url": "/photos/b.jpg", "credit": "https://blog.example/b"},
            {"url": "/photos/c.jpg", "credit": "https://ig.example/c"}])
        self.assertEqual(pages_mock.call_count, 3)
        calls = download.call_args_list
        self.assertEqual(calls[0].args, ("https://img.example/user.jpg", True, 0))
        for call in calls[1:]:
            self.assertIs(call.args[1], False)
            self.assertEqual(call.args[2], app.MIN_PHOTO_SIDE)

    def test_find_photos_drops_duplicates_and_failures(self):
        place = {"name": "n", "area": "a"}
        pages = ["https://a.example/1", "https://a.example/2", "https://a.example/3"]
        with mock.patch.object(app, "photo_pages", return_value=pages), \
                mock.patch.object(app, "page_pictures",
                                  return_value=("https://og.example/x.jpg", [])), \
                mock.patch.object(app, "download_photo",
                                  return_value="/photos/same.jpg"):
            self.assertEqual(len(app.find_photos(place)), 1)
        with mock.patch.object(app, "photo_pages", return_value=pages), \
                mock.patch.object(app, "page_pictures",
                                  return_value=("https://og.example/x.jpg", [])), \
                mock.patch.object(app, "download_photo", return_value=""):
            self.assertEqual(app.find_photos(place), [])
        with mock.patch.object(app, "photo_pages", return_value=pages), \
                mock.patch.object(app, "page_pictures", return_value=("", [])), \
                mock.patch.object(app, "download_photo") as download:
            self.assertEqual(app.find_photos(place), [])
            download.assert_not_called()

    def test_find_photos_stops_at_the_limit(self):
        place = {"name": "n", "area": "a"}
        pages = ["https://p.example/%d" % i for i in range(1, 13)]
        with mock.patch.object(app, "photo_pages", return_value=pages), \
                mock.patch.object(app, "page_pictures",
                                  side_effect=lambda u: (u + ".jpg", [])) as og_mock, \
                mock.patch.object(app, "download_photo",
                                  side_effect=lambda u, any_format=False, min_side=0: "/photos/"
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

    def test_page_pictures_skips_profiles_without_reading_them(self):
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app, "fetch_html") as fetch:
            self.assertEqual(app.page_pictures("https://www.facebook.com/shioyavietnam"), ("", []))
        fetch.assert_not_called()

    def test_page_pictures_skips_a_redirect_to_a_profile(self):
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app, "fetch_html",
                                  return_value=('<html><head><meta property="og:image" '
                                                'content="https://cdn.example/a.jpg">'
                                                '</head></html>',
                                                "https://www.instagram.com/shioya.vietnam/")):
            self.assertEqual(app.page_pictures("https://short.example/x"), ("", []))

    def test_find_photos_asks_again_when_nothing_found(self):
        place = {"name": "n", "area": "a", "source": "", "photo": ""}
        with mock.patch.object(app, "photo_pages",
                               side_effect=[["https://a.example/1"],
                                            ["https://a.example/1", "https://b.example/2"]]) as pages_mock, \
                mock.patch.object(app, "page_pictures",
                                  side_effect=lambda u: ("" if u.endswith("/1")
                                                         else "https://og.example/2.jpg", [])) as og_mock, \
                mock.patch.object(app, "download_photo",
                                  side_effect=lambda u, any_format=False, min_side=0: "/photos/2.jpg"):
            result = app.find_photos(place)
        self.assertEqual(result, [{"url": "/photos/2.jpg", "credit": "https://b.example/2"}])
        self.assertEqual(pages_mock.call_count, 2)
        self.assertEqual(og_mock.call_count, 2)

    def test_find_photos_asks_only_once_when_it_worked(self):
        place = {"name": "n", "area": "a"}
        with mock.patch.object(app, "photo_pages",
                               return_value=["https://a.example/1"]) as pages_mock, \
                mock.patch.object(app, "page_pictures",
                                  return_value=("https://og.example/1.jpg", [])), \
                mock.patch.object(app, "download_photo",
                                  side_effect=lambda u, any_format=False, min_side=0: "/photos/1.jpg"):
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
        self.add_place("done", photo="/photos/" + "a" * 24 + ".jpg",
                       photo_pass=app.PHOTO_PASS)
        self.add_place("old", photo="/photos/" + "b" * 24 + ".jpg")
        self.add_place("remote", photo="https://img.example/x.jpg")
        self.add_place("none", photo="")
        self.add_place("nokey")
        self.add_place("asked", photo="", photo_pass=app.PHOTO_PASS)
        app.queue_missing_photos()
        self.assertEqual(app.PHOTO_PENDING - app.IDS, {"old", "remote", "none", "nokey"})

    def test_photo_size(self):
        self.assertEqual(app.photo_size(jpeg(640, 480)), (640, 480))
        self.assertEqual(app.photo_size(jpeg(361, 640, marker=0xC2)), (361, 640))
        self.assertEqual(app.photo_size(b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR"
                                        + struct.pack(">II", 800, 600) + b"\x00" * 20),
                         (800, 600))
        self.assertEqual(app.photo_size(b"GIF89a" + struct.pack("<HH", 320, 240) + b"\x00" * 20),
                         (320, 240))
        self.assertEqual(app.photo_size(b"RIFF\x00\x00\x00\x00WEBPVP8X"
                                        + (10).to_bytes(4, "little") + b"\x00" * 4
                                        + (1023).to_bytes(3, "little")
                                        + (767).to_bytes(3, "little")),
                         (1024, 768))
        self.assertEqual(app.photo_size(b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 4
                                        + b"\x00\x00\x00\x9d\x01\x2a"
                                        + struct.pack("<HH", 500, 281) + b"\x00" * 10),
                         (500, 281))
        self.assertEqual(app.photo_size(b"RIFF\x00\x00\x00\x00WEBPVP8L" + b"\x00" * 4
                                        + b"\x2f"
                                        + ((400 - 1) | ((300 - 1) << 14)).to_bytes(4, "little")
                                        + b"\x00" * 10),
                         (400, 300))
        self.assertEqual(app.photo_size(b"<html>" + b"x" * 100), (0, 0))
        self.assertEqual(app.photo_size(JPEG), (0, 0))
        self.assertEqual(app.photo_size(b"\xff\xd8\xff"), (0, 0))
        self.assertEqual(app.photo_size(b""), (0, 0))

    def test_download_checks_the_size(self):
        for data, min_side, want in ((jpeg(640, 480), 400, ".jpg"),
                                     (jpeg(640, 480), 500, ""),
                                     (JPEG, 250, ""),
                                     (JPEG, 0, ".jpg")):
            with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                    mock.patch.object(app.OPENER, "open",
                                      side_effect=lambda *a, **k: opening(data)(*a, **k)):
                result = app.download_photo("https://cdn.example/a", False, min_side)
            if want == "":
                self.assertEqual(result, "")
            else:
                self.assertTrue(result.endswith(want), result)

    def test_parser_collects_image_addresses(self):
        parser = app.MetaParser()
        parser.feed('<img src="/a.jpg">'
                    '<img src="data:image/gif;base64,AAAA" data-src="https://cdn.example/b.jpg">'
                    '<img data-lazy-src="https://cdn.example/c.jpg" src="/placeholder.gif">'
                    '<img src="/a.jpg">'
                    '<img src="data:image/gif;base64,AAAA">'
                    '<img alt="x">')
        self.assertEqual(parser.images,
                         ["/a.jpg", "https://cdn.example/b.jpg", "https://cdn.example/c.jpg"])

    def test_photo_key(self):
        self.assertEqual(
            app.photo_key("https://pics.example/api/content/abc.jpeg?format=jpeg&w=1000&h=1000"),
            app.photo_key("https://PICS.example/api/content/abc.jpeg?format=webp&h=500&w=500"))
        self.assertNotEqual(app.photo_key("https://a.example/1.jpg"),
                            app.photo_key("https://a.example/2.jpg"))
        self.assertNotEqual(app.photo_key("https://a.example/1.jpg"),
                            app.photo_key("https://b.example/1.jpg"))
        self.assertNotEqual(app.photo_key("https://a.example/image?id=1"),
                            app.photo_key("https://a.example/image?id=2"))
        self.assertEqual(app.photo_key("/photos/x.jpg"), "/photos/x.jpg")
        self.assertEqual(app.photo_key(""), "")
        self.assertEqual(app.photo_key("http://[bad"), "http://[bad")

    def test_photo_key_follows_content_names_across_hosts(self):
        proxy = "https://axwwgrkdco.cloudimg.io/v7/__gmpics3__/36b1ea2411da4190ac85d442b7c2e864.jpeg?width=1000"
        site = ("https://prod-pics.guide.michelin.com/api/public/content/"
                "36B1EA2411DA4190AC85D442B7C2E864.jpeg?format=jpeg&w=1000&h=1000")
        other = "https://prod-pics.guide.michelin.com/api/public/content/46b1ea2411da4190ac85d442b7c2e864.jpeg"
        self.assertEqual(app.photo_key(proxy), app.photo_key(site))
        self.assertNotEqual(app.photo_key(site), app.photo_key(other))
        self.assertNotEqual(app.photo_key("https://a.example/x/photo.jpg"),
                            app.photo_key("https://b.example/y/photo.jpg"))
        place = {"name": "n", "area": "a", "source": "https://src.example/p"}
        with mock.patch.object(app, "page_pictures", return_value=(site, [])), \
                mock.patch.object(app, "download_photo", return_value="/photos/x.jpg") as download:
            self.assertEqual(app.find_photos(place, 8, {proxy}, search=False), [])
        download.assert_not_called()

    def test_parser_skips_pictures_that_link_elsewhere(self):
        parser = app.MetaParser()
        parser.feed('<img src="/own1.jpg">'
                    '<a href="/restaurant/other"><div><img src="/other.jpg"></div></a>'
                    '<a href="https://cdn.example/full.jpg?x=1"><img src="/thumb.jpg"></a>'
                    '<a href="#"><img src="/hash.jpg"></a>'
                    '<a href="javascript:void(0)"><img src="/js.jpg"></a>'
                    '<a><img src="/nohref.jpg"></a>'
                    '<a href="/ad/click/3"><img src="/ad.jpg"></a><img src="/after.jpg">'
                    '<img class="site-logo-light" src="/brand.jpg">'
                    '<img class="wp-image-12 size-large" src="/content.jpg">'
                    '<a href="http://[bad"><img src="/badlink.jpg"></a>')
        self.assertEqual(parser.images,
                         ["/own1.jpg", "/thumb.jpg", "/hash.jpg", "/js.jpg",
                          "/nohref.jpg", "/after.jpg", "/content.jpg"])

    def test_parser_reads_noscript_copies(self):
        parser = app.MetaParser()
        parser.feed('<img ci-src="https://pics.example/c/abc.jpeg?format=webp" alt="Interior">'
                    '<noscript><img src="https://pics.example/c/abc.jpeg?format=webp&amp;w=500"/></noscript>'
                    '<img src="/b.jpg">')
        self.assertEqual(parser.images, ["https://pics.example/c/abc.jpeg?format=webp&w=500", "/b.jpg"])

    def test_page_pictures_lists_pictures_inside(self):
        imgs = ["/wp/a.jpg", "https://cdn.example/og.jpg", "https://cdn.example/b.webp?w=800",
                "https://cdn.example/c.png", "https://cdn.example/icons/d.jpg",
                "http://cdn.example/e.jpg", "https://cdn.example/site-logo.jpg",
                "https://cdn.example/noext", "https://cdn.example/templates/panel.jpg"]
        imgs += ["https://cdn.example/n%d.jpg" % i for i in range(10)]
        body = "".join('<img src="%s">' % src for src in imgs)
        html = ('<html><head><meta property="og:image" content="https://cdn.example/og.jpg">'
                '</head><body>' + body + '</body></html>')
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app, "fetch_html",
                                  return_value=(html, "https://site.example/post/1")):
            preview, inside = app.page_pictures("https://site.example/post/1")
        self.assertEqual(preview, "https://cdn.example/og.jpg")
        self.assertEqual(inside[:2], ["https://cdn.example/b.webp?w=800",
                                      "https://cdn.example/n0.jpg"])
        self.assertNotIn("https://site.example/wp/a.jpg", inside)
        self.assertEqual(len(inside), app.INSIDE_CANDIDATES)
        for excluded in ("https://cdn.example/og.jpg", "https://cdn.example/c.png",
                         "https://cdn.example/icons/d.jpg", "http://cdn.example/e.jpg",
                         "https://cdn.example/site-logo.jpg", "https://cdn.example/noext",
                         "https://cdn.example/templates/panel.jpg"):
            self.assertNotIn(excluded, inside)

    def test_page_pictures_drops_other_sizes_of_the_preview(self):
        pics = "https://pics.example/api/content/"
        html = ('<html><head><meta property="og:image" content="' + pics
                + 'abc.jpeg?format=jpeg&amp;w=1000&amp;h=1000"></head><body>'
                '<img src="' + pics + 'abc.jpeg?format=webp&amp;w=500&amp;h=500">'
                '<img src="' + pics + 'def.jpeg?format=webp&amp;w=500&amp;h=500">'
                '<img src="' + pics + 'def.jpeg?format=webp&amp;w=200&amp;h=200">'
                '<a href="/restaurant/other"><img src="' + pics
                + 'zzz.jpeg?format=webp&amp;w=500&amp;h=500"></a></body></html>')
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app, "fetch_html",
                                  return_value=(html, "https://site.example/r/1")):
            self.assertEqual(app.page_pictures("https://site.example/r/1"),
                             (pics + "abc.jpeg?format=jpeg&w=1000&h=1000",
                              [pics + "def.jpeg?format=webp&w=500&h=500"]))

    def test_page_pictures_only_from_the_preview_host(self):
        html = ('<html><head><meta property="og:image" content="https://pics.example/c/abc.jpg">'
                '</head><body>'
                '<img src="https://pics.example/c/def.jpg">'
                '<img src="https://other.example/x/guide.jpg">'
                '<img src="https://PICS.example/c/ghi.jpg">'
                '<img src="/local/own.jpg"></body></html>')
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app, "fetch_html",
                                  return_value=(html, "https://site.example/r/1")):
            self.assertEqual(app.page_pictures("https://site.example/r/1"),
                             ("https://pics.example/c/abc.jpg",
                              ["https://pics.example/c/def.jpg",
                               "https://PICS.example/c/ghi.jpg"]))
        html = ('<html><head></head><body>'
                '<img src="https://pics.example/c/def.jpg"></body></html>')
        with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
                mock.patch.object(app, "fetch_html",
                                  return_value=(html, "https://site.example/r/1")):
            self.assertEqual(app.page_pictures("https://site.example/r/1"), ("", []))

    def test_find_photos_fills_up_from_inside_the_pages(self):
        place = {"name": "n", "area": "a"}
        with mock.patch.object(app, "photo_pages",
                               return_value=["https://a.example/1", "https://b.example/2"]), \
                mock.patch.object(app, "page_pictures",
                                  side_effect=lambda u: {
                                      "https://a.example/1": ("https://og.example/1.jpg",
                                                              ["https://a.example/i1.jpg",
                                                               "https://a.example/i2.jpg",
                                                               "https://a.example/i3.jpg"]),
                                      "https://b.example/2": ("", ["https://b.example/j1.jpg"]),
                                  }[u]), \
                mock.patch.object(app, "download_photo",
                                  side_effect=lambda u, any_format=False, min_side=0: "/photos/"
                                  + u.rsplit("/", 1)[1]) as dl:
            result = app.find_photos(place)
        self.assertEqual(result, [
            {"url": "/photos/1.jpg", "credit": "https://a.example/1"},
            {"url": "/photos/i1.jpg", "credit": "https://a.example/1"},
            {"url": "/photos/i2.jpg", "credit": "https://a.example/1"},
            {"url": "/photos/j1.jpg", "credit": "https://b.example/2"}])
        self.assertNotIn(mock.call("https://a.example/i3.jpg", False, app.MIN_INSIDE_SIDE),
                         dl.call_args_list)
        calls = [call for call in dl.call_args_list
                 if call.args[0] == "https://a.example/i1.jpg"]
        self.assertEqual(calls[0].args, ("https://a.example/i1.jpg", False, app.MIN_INSIDE_SIDE))

    def test_find_photos_inside_counts_only_kept_pictures(self):
        place = {"name": "n", "area": "a"}
        pages = ["https://a.example/1"]
        with mock.patch.object(app, "photo_pages", return_value=pages), \
                mock.patch.object(app, "page_pictures",
                                  return_value=("", ["https://a.example/bad.jpg",
                                                     "https://a.example/i1.jpg",
                                                     "https://a.example/i2.jpg",
                                                     "https://a.example/i3.jpg"])), \
                mock.patch.object(app, "download_photo",
                                  side_effect=lambda u, any_format=False, min_side=0:
                                  "" if u.endswith("bad.jpg") else "/photos/"
                                  + u.rsplit("/", 1)[1]):
            result = app.find_photos(place)
        self.assertEqual([photo["url"] for photo in result],
                         ["/photos/i1.jpg", "/photos/i2.jpg"])

    def test_find_photos_limit_and_have(self):
        place = {"name": "n", "area": "a"}
        pages = ["https://p.example/%d" % i for i in range(1, 6)]

        def run(limit=app.MAX_PHOTOS, have=()):
            with mock.patch.object(app, "photo_pages", return_value=pages), \
                    mock.patch.object(app, "page_pictures",
                                      side_effect=lambda u: ("https://og.example/"
                                                             + u.rsplit("/", 1)[1] + ".jpg", [])) \
                    as og, \
                    mock.patch.object(app, "download_photo",
                                      side_effect=lambda u, any_format=False, min_side=0:
                                      "/photos/" + u.rsplit("/", 1)[1]) as dl:
                result = app.find_photos(place, limit, have)
            return result, og, dl

        result, og, _ = run(2)
        self.assertEqual(len(result), 2)
        self.assertEqual(og.call_count, 2)

        result, _, dl = run(8, {"https://og.example/1.jpg"})
        self.assertFalse(any(call.args[0] == "https://og.example/1.jpg"
                             for call in dl.call_args_list))
        self.assertEqual(len(result), 4)

        result, _, _ = run(8, {"/photos/2.jpg"})
        self.assertNotIn("/photos/2.jpg", [photo["url"] for photo in result])
        self.assertEqual(len(result), 4)

        with mock.patch.object(app, "photo_pages") as pages_mock:
            self.assertEqual(app.find_photos(place, 0), [])
        pages_mock.assert_not_called()

    def test_find_photos_without_search(self):
        place = {"name": "n", "area": "a", "source": "https://src.example/p"}
        with mock.patch.object(app, "photo_pages",
                               return_value=["https://other.example/1"]) as pages_mock, \
                mock.patch.object(app, "page_pictures",
                                  return_value=("https://og.example/s.jpg",
                                                ["https://src.example/i1.jpg"])) as page_mock, \
                mock.patch.object(app, "download_photo",
                                  side_effect=lambda u, any_format=False, min_side=0:
                                  "/photos/" + u.rsplit("/", 1)[1]):
            result = app.find_photos(place, 8, (), search=False)
        self.assertEqual(result, [{"url": "/photos/s.jpg", "credit": "https://src.example/p"},
                                  {"url": "/photos/i1.jpg", "credit": "https://src.example/p"}])
        pages_mock.assert_not_called()
        page_mock.assert_called_once_with("https://src.example/p")

        with mock.patch.object(app, "photo_pages",
                               return_value=["https://other.example/1"]) as pages_mock, \
                mock.patch.object(app, "page_pictures", return_value=("", [])), \
                mock.patch.object(app, "download_photo",
                                  side_effect=lambda u, any_format=False, min_side=0:
                                  "/photos/" + u.rsplit("/", 1)[1]):
            self.assertEqual(app.find_photos(place, 8, (), search=False), [])
        pages_mock.assert_not_called()

        with mock.patch.object(app, "photo_pages",
                               return_value=["https://other.example/1"]) as pages_mock, \
                mock.patch.object(app, "page_pictures",
                                  return_value=("https://og.example/s.jpg",
                                                ["https://src.example/i1.jpg"])), \
                mock.patch.object(app, "download_photo",
                                  side_effect=lambda u, any_format=False, min_side=0:
                                  "/photos/" + u.rsplit("/", 1)[1]):
            app.find_photos(place, 8)
        self.assertEqual(pages_mock.call_count, 1)

    def test_find_photos_skips_other_sizes_of_listed_pictures(self):
        place = {"name": "n", "area": "a", "source": "https://src.example/p"}
        dl = mock.Mock(side_effect=lambda u, any_format=False, min_side=0:
                       "/photos/" + u.split("?")[0].rsplit("/", 1)[1])
        with mock.patch.object(app, "page_pictures",
                               return_value=("https://pics.example/c/abc.jpeg?format=jpeg&w=1000&h=1000",
                                             ["https://pics.example/c/def.jpeg?format=webp&w=500&h=500",
                                              "https://pics.example/c/ghi.jpeg?format=webp&w=500&h=500"])), \
                mock.patch.object(app, "download_photo", dl):
            result = app.find_photos(place, 8,
                                     {"https://pics.example/c/def.jpeg?format=webp&h=500&w=500"},
                                     search=False)
        self.assertEqual([p["url"] for p in result], ["/photos/abc.jpeg", "/photos/ghi.jpeg"])
        self.assertFalse(any("def.jpeg" in call.args[0] for call in dl.call_args_list))

        with mock.patch.object(app, "page_pictures",
                               return_value=("https://pics.example/c/abc.jpeg?w=1000",
                                             ["https://pics.example/c/abc.jpeg?w=500"])), \
                mock.patch.object(app, "download_photo",
                                  side_effect=lambda u, any_format=False, min_side=0:
                                  "/photos/" + u.split("?")[0].rsplit("/", 1)[1]) as dl2:
            result = app.find_photos(place, 8, (), search=False)
        self.assertEqual(len(result), 1)
        self.assertEqual(dl2.call_count, 1)

    def test_listed_photos(self):
        self.assertEqual(app.listed_photos({"photo": "https://a/1.jpg", "credit": "c",
                                            "photos": [{"url": "https://a/2.jpg", "credit": "d"},
                                                       {"credit": "no url"}]}),
                         [{"url": "https://a/1.jpg", "credit": "c"},
                          {"url": "https://a/2.jpg", "credit": "d"}])
        self.assertEqual(app.listed_photos({"name": "x"}), [])
        self.assertEqual(app.listed_photos({"photo": "https://a/1.jpg"}),
                         [{"url": "https://a/1.jpg", "credit": ""}])

    def test_store_photos_tops_up_a_spot(self):
        self.add_place("p1", photo="/photos/a.jpg", credit="https://src.example/p",
                       photos=[{"url": "/photos/b.jpg", "credit": "c1"}])
        with mock.patch.object(app, "find_photos",
                               return_value=[{"url": "/photos/n.jpg", "credit": "c2"}]) as find:
            app.store_photos("p1")
        stored = self.stored("p1")
        self.assertEqual(stored["photo"], "/photos/a.jpg")
        self.assertEqual(stored["credit"], "https://src.example/p")
        self.assertEqual(stored["photos"],
                         [{"url": "/photos/b.jpg", "credit": "c1"},
                          {"url": "/photos/n.jpg", "credit": "c2"}])
        self.assertEqual(stored["photo_pass"], app.PHOTO_PASS)
        self.assertEqual(find.call_args.args[1], app.MAX_PHOTOS - 2)
        self.assertEqual(find.call_args.args[2], {"/photos/a.jpg", "/photos/b.jpg"})

    def test_store_photos_marks_the_pass_when_nothing_new(self):
        self.add_place("p1", photo="/photos/a.jpg")
        with mock.patch.object(app, "find_photos", return_value=[]):
            app.store_photos("p1")
        stored = self.stored("p1")
        self.assertEqual(stored["photo"], "/photos/a.jpg")
        self.assertEqual(stored["photos"], [])
        self.assertEqual(stored["photo_pass"], app.PHOTO_PASS)

    def test_store_catalog_photos(self):
        place = app.PLACES[0]
        found = [{"url": "/photos/x.jpg", "credit": "https://p.example/1"}]
        with mock.patch.object(app, "find_photos", return_value=found) as find:
            app.store_catalog_photos(place["id"])
        with app.connect() as db:
            row = db.execute("SELECT pass, data FROM catalog_photos WHERE id = ?",
                             (place["id"],)).fetchone()
        self.assertEqual(json.loads(row[1]), found)
        self.assertEqual(row[0], app.PHOTO_PASS)
        self.assertEqual(find.call_args.args[0]["name"], place["name"])
        self.assertNotIn("photo", find.call_args.args[0])
        self.assertEqual(find.call_args.args[1],
                         max(app.MIN_CATALOG_EXTRA, app.MAX_PHOTOS - len(app.listed_photos(place))))
        self.assertEqual(find.call_args.args[2],
                         {photo["url"] for photo in app.listed_photos(place)})
        self.assertEqual(find.call_args.kwargs, {"search": False, "more": app.MORE.get(place["id"], [])})
        with mock.patch.object(app, "find_photos", return_value=[]):
            app.store_catalog_photos(app.PLACES[1]["id"])
        with app.connect() as db:
            row = db.execute("SELECT 1 FROM catalog_photos WHERE id = ?",
                             (app.PLACES[1]["id"],)).fetchone()
        self.assertIsNone(row)

    def test_queue_missing_photos_covers_the_catalog(self):
        first = app.PLACES[0]["id"]
        second = app.PLACES[1]["id"]
        third = app.PLACES[2]["id"]
        with app.connect() as db:
            db.execute("INSERT INTO catalog_photos VALUES (?, ?, ?)",
                       (first, app.PHOTO_PASS, "[]"))
            db.execute("INSERT INTO catalog_photos VALUES (?, ?, ?)",
                       (third, app.PHOTO_PASS - 1, "[]"))
            db.execute("INSERT INTO trip(id, hidden) VALUES (?, 1)", (second,))
        app.queue_missing_photos()
        self.assertEqual(app.PHOTO_PENDING & app.IDS, app.IDS - {first, second})

    def test_added_spots_go_before_built_in_places(self):
        catalog_id = app.PLACES[0]["id"]
        app.queue_photos(catalog_id)
        app.queue_photos("custom-a")
        with mock.patch.object(app, "store_photos") as store, \
                mock.patch.object(app, "store_catalog_photos") as store_catalog:
            app.photo_step()
        store.assert_called_once_with("custom-a")
        store_catalog.assert_not_called()
        with mock.patch.object(app, "store_photos"), \
                mock.patch.object(app, "store_catalog_photos") as store_catalog:
            app.photo_step()
        store_catalog.assert_called_once_with(catalog_id)
        self.assertEqual(app.PHOTO_PENDING, set())

    def test_find_photos_copies_hand_picked_pictures_first(self):
        place = {"name": "n", "area": "a", "source": "https://src.example/p"}
        more = [{"url": "https://pics.example/a.jpg", "credit": "https://blog.example/a"},
                {"url": "https://pics.example/b.jpg", "credit": "https://blog.example/b"},
                {"url": "https://pics.example/b.jpg?w=200", "credit": "https://blog.example/b"},
                {"url": "https://pics.example/c.jpg"}]

        def copies():
            return (mock.patch.object(app, "page_pictures",
                                      return_value=("https://og.example/s.jpg", [])),
                    mock.patch.object(app, "download_photo",
                                      side_effect=lambda u, any_format=False, min_side=0:
                                      "/photos/" + u.split("?")[0].rsplit("/", 1)[1]))

        with copies()[0], copies()[1]:
            result = app.find_photos(place, 8, {"https://pics.example/a.jpg?size=big"},
                                     search=False, more=more)
        self.assertEqual(result, [{"url": "/photos/b.jpg", "credit": "https://blog.example/b"},
                                  {"url": "/photos/c.jpg", "credit": ""},
                                  {"url": "/photos/s.jpg", "credit": "https://src.example/p"}])
        with copies()[0], copies()[1]:
            result = app.find_photos(place, 1, (), search=False, more=more)
        self.assertEqual(result, [{"url": "/photos/a.jpg", "credit": "https://blog.example/a"}])

    def test_find_photos_reports_whether_the_agent_answered(self):
        place = {"name": "n", "area": "a"}
        with mock.patch.object(app, "photo_pages", return_value=None) as pages:
            status = {}
            self.assertEqual(app.find_photos(place, 8, (), status=status), [])
            self.assertEqual(status, {"answered": False})
            self.assertEqual(pages.call_count, 2)
        with mock.patch.object(app, "photo_pages", side_effect=[None, []]):
            status = {}
            app.find_photos(place, 8, (), status=status)
            self.assertEqual(status, {"answered": True})
        with mock.patch.object(app, "photo_pages", return_value=[]):
            status = {}
            app.find_photos(place, 8, (), status=status)
            self.assertEqual(status, {"answered": True})
        with mock.patch.object(app, "photo_pages", return_value=None) as pages:
            status = {}
            app.find_photos(place, 8, (), search=False, status=status)
            self.assertEqual(status, {"answered": True})
            pages.assert_not_called()
        with mock.patch.object(app, "photo_pages", return_value=None):
            status = {}
            self.assertEqual(app.find_photos(place, 0, (), status=status), [])
            self.assertEqual(status, {})

    def test_store_photos_waits_for_the_agent(self):
        def unanswered(found):
            return lambda place, limit, have, status=None: (status.update(answered=False),
                                                            found)[1]

        self.add_place("p1", photo="/photos/a.jpg")
        with mock.patch.object(app, "find_photos",
                               side_effect=unanswered([{"url": "/photos/n.jpg", "credit": "c"}])):
            app.store_photos("p1")
        stored = self.stored("p1")
        self.assertEqual(stored["photo"], "/photos/a.jpg")
        self.assertEqual(stored["photos"], [{"url": "/photos/n.jpg", "credit": "c"}])
        self.assertNotIn("photo_pass", stored)
        self.add_place("p2", photo="")
        with mock.patch.object(app, "LOOKUP_ENABLED", True), \
                mock.patch.object(app, "find_photos", side_effect=unanswered([])):
            app.store_photos("p2")
        stored = self.stored("p2")
        self.assertNotIn("photo_pass", stored)
        self.assertNotIn("photos", stored)

    def test_store_photos_finishes_a_spot_the_agent_found_nothing_for(self):
        self.add_place("p1", photo="")
        with mock.patch.object(app, "LOOKUP_ENABLED", True), \
                mock.patch.object(app, "find_photos", return_value=[]):
            app.store_photos("p1")
        stored = self.stored("p1")
        self.assertEqual(stored["photo_pass"], app.PHOTO_PASS)
        self.assertEqual(stored["photo"], "")
        self.assertNotIn("photos", stored)

    def test_store_catalog_photos_passes_hand_picked_pictures(self):
        place_id = sorted(app.MORE)[0]
        with mock.patch.object(app, "find_photos", return_value=[]) as find:
            app.store_catalog_photos(place_id)
        self.assertEqual(find.call_args.kwargs["more"], app.MORE[place_id])
        self.assertGreaterEqual(len(app.MORE[place_id]), 1)
        self.assertIs(find.call_args.kwargs["search"], False)

    def test_hand_picked_pictures_are_well_formed(self):
        self.assertTrue(app.MORE)
        self.assertLessEqual(set(app.MORE), app.IDS)
        for place in app.PLACES:
            self.assertNotIn("more", place)
        for place_id, pictures in app.MORE.items():
            for picture in pictures:
                self.assertTrue(picture["url"].startswith("https://"), (place_id, picture))
                self.assertTrue(picture["credit"].startswith("https://"), (place_id, picture))
            keys = [app.photo_key(photo["url"])
                    for photo in app.listed_photos(app.BY_ID[place_id]) + pictures]
            self.assertEqual(len(keys), len(set(keys)), place_id)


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
        app.queue_photos(next(iter(app.IDS)))  # a built-in place fills up quietly
        status, _, body = self.get("/api/trip")
        self.assertEqual(json.loads(body)["finding_photos"], ["aa", "zz"])

    def test_trip_adds_found_pictures_to_built_in_places(self):
        place = app.PLACES[0]
        other = app.PLACES[1]
        extra = [{"url": "/photos/" + "c" * 24 + ".jpg", "credit": "https://p.example/1"}]
        with app.connect() as db:
            db.execute("INSERT INTO catalog_photos VALUES (?, ?, ?)",
                       (place["id"], app.PHOTO_PASS, json.dumps(extra)))
        status, _, body = self.get("/api/trip")
        self.assertEqual(status, 200)
        by_id = {item["id"]: item for item in json.loads(body)["places"]}
        self.assertEqual(by_id[place["id"]]["photos"], (place.get("photos") or []) + extra)
        self.assertEqual(by_id[other["id"]], other)
        self.assertNotIn(extra[0], app.PLACES[0].get("photos") or [])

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

    def test_trip_does_not_send_hand_picked_lists(self):
        status, _, body = self.get("/api/trip")
        self.assertEqual(status, 200)
        places = json.loads(body)["places"]
        for place in places:
            self.assertNotIn("more", place)
        self.assertEqual(sum(1 for place in places if place["id"] in app.IDS), len(app.PLACES))


if __name__ == "__main__":
    unittest.main()