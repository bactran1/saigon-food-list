import io
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: E402


def run(url, html="", final_url=None, error=None):
    if error:
        fetch = mock.Mock(side_effect=error)
    else:
        fetch = mock.Mock(return_value=(html, final_url or url))
    with mock.patch.object(app, "public_url", side_effect=lambda u: u), \
            mock.patch.object(app, "fetch_html", fetch):
        return app.extract_place(url), fetch


class ImportTests(unittest.TestCase):
    def test_instagram_post(self):
        url = "https://www.instagram.com/p/AbC123/"
        photo = "https://cdn.example/" + "a" * 560 + ".jpg"
        html = (
            "<html><head>"
            "<title>Instagram</title>"
            '<meta property="og:site_name" content="Instagram">'
            '<meta property="og:title" content="Logan on Instagram: &quot;Pho Le, District 5\n\nBest brisket pho of the trip.&quot;">'
            f'<meta property="og:image" content="{photo}">'
            "</head></html>")
        result, _ = run(url, html)
        self.assertEqual(result["name"], "Pho Le, District 5")
        self.assertEqual(result["summary"],
                         "Pho Le, District 5 Best brisket pho of the trip.")
        self.assertEqual(result["photo"], photo)
        self.assertEqual(result["source"], url)
        self.assertNotIn("hint", result)

    def test_instagram_profile(self):
        url = "https://www.instagram.com/ansapsaigon/"
        html = (
            "<html><head>"
            '<meta property="og:title" content="Ong Sap (@ansapsaigon) \u2022 Instagram photos and videos">'
            "</head></html>")
        result, _ = run(url, html)
        self.assertEqual(result["name"], "Ong Sap (@ansapsaigon)")

    def test_facebook_page(self):
        url = "https://www.facebook.com/banhmihuynhhoa"
        html = (
            "<html><head>"
            "<title>Banh Mi Huynh Hoa | Ho Chi Minh City </title>"
            '<meta property="og:title" content="Banh Mi Huynh Hoa | Ho Chi Minh City ">'
            "</head></html>")
        result, _ = run(url, html)
        self.assertEqual(result["name"], "Banh Mi Huynh Hoa")

    def test_og_title_beats_title(self):
        url = "https://www.instagram.com/reel/XyZ/"
        html = (
            "<html><head>"
            "<title>InstagramInstagramCloseMore options</title>"
            '<meta property="og:title" content="Great bowl at Pho Hoa">'
            "</head></html>")
        result, _ = run(url, html)
        self.assertEqual(result["name"], "Great bowl at Pho Hoa")

    def test_jsonld_restaurant(self):
        url = "https://guide.michelin.com/vn/en/x/restaurant/banh-xeo-46a"
        html = (
            "<html><head>"
            '<meta property="og:title" content="Banh Xeo 46A \u2013 Ho Chi Minh City - a MICHELIN Guide Restaurant">'
            '<meta property="og:site_name" content="MICHELIN Guide">'
            '<script type="application/ld+json">'
            '{"@type":"Restaurant","name":"Banh Xeo 46A","address":'
            '{"@type":"PostalAddress","streetAddress":"46 Dinh Cong Trang Street",'
            '"addressLocality":"Ho Chi Minh City"}}'
            "</script>"
            "</head></html>")
        result, _ = run(url, html)
        self.assertEqual(result["name"], "Banh Xeo 46A")
        self.assertEqual(result["area"],
                         "46 Dinh Cong Trang Street, Ho Chi Minh City")

    def test_maps_place_url_needs_no_fetch(self):
        url = ("https://www.google.com/maps/place/"
               "B%C3%A1nh+M%C3%AC+Hu%E1%BB%B3nh+Hoa/@10.7715,106.6923,17z")
        result, fetch = run(url)
        self.assertEqual(result["name"], "B\u00e1nh M\u00ec Hu\u1ef3nh Hoa")
        self.assertEqual(result["area"], "")
        self.assertEqual(result["source"], url)
        fetch.assert_not_called()

    def test_maps_search_url(self):
        url = ("https://www.google.com/maps/search/"
               "?api=1&query=Banh+Mi+Huynh+Hoa+Ho+Chi+Minh")
        result, fetch = run(url)
        self.assertEqual(result["name"], "Banh Mi Huynh Hoa Ho Chi Minh")
        fetch.assert_not_called()

    def test_maps_short_link(self):
        url = "https://maps.app.goo.gl/AbCdEf123"
        final_url = ("https://www.google.com/maps/place/"
                     "Secret+Garden+Restaurant,+158+Pasteur,+B%E1%BA%BFn+Ngh%C3%A9,"
                     "+Qu%E1%BA%ADn+1/data=!4m2!3m1!1s0x0:0x0")
        result, fetch = run(url, "<html><head><title>Google Maps</title></head></html>",
                            final_url=final_url)
        self.assertEqual(result["name"], "Secret Garden Restaurant")
        self.assertEqual(result["area"], "158 Pasteur, B\u1ebfn Ngh\u00e9, Qu\u1eadn 1")
        self.assertEqual(result["source"], url)
        fetch.assert_called_once()

    def test_maps_without_place_is_unreadable(self):
        url = "https://www.google.com/maps/@10.77,106.69,15z"
        html = (
            "<html><head>"
            "<title>Google Maps</title>"
            '<meta property="og:title" content="Google Maps">'
            '<meta property="og:site_name" content="Google Maps">'
            "</head></html>")
        result, _ = run(url, html)
        self.assertIn("hint", result)
        self.assertEqual(result["name"], "")
        self.assertEqual(result["source"], url)

    def test_refused_site_reports_status(self):
        url = "https://www.foody.vn/ho-chi-minh/pho-thin"
        error = app.Unreadable("refused automatic reading (HTTP 403)")
        result, _ = run(url, error=error)
        self.assertTrue(result["hint"].startswith(
            "foody.vn refused automatic reading (HTTP 403)"))
        self.assertEqual(result["source"], url)

    def test_generic_shell_title_is_unreadable(self):
        url = "https://www.tiktok.com/@someone/video/123"
        html = "<html><head><title>TikTok - Make Your Day</title></head></html>"
        result, _ = run(url, html)
        self.assertIn("hint", result)

    def test_empty_page_is_unreadable(self):
        url = "https://shopeefood.vn/ho-chi-minh/some-shop"
        html = ('<html><head></head><body><div id="app"></div></body></html>')
        result, _ = run(url, html)
        self.assertIn("hint", result)

    def test_title_only_blog_still_imports(self):
        url = "https://quanan.com.vn/com-tam-ba-ghien"
        html = "<html><head><title>Com tam Ba Ghien</title></head></html>"
        result, _ = run(url, html)
        self.assertEqual(result["name"], "Com tam Ba Ghien")
        self.assertNotIn("hint", result)

    def test_oversized_photo_is_dropped(self):
        url = "https://example.com/a"
        html = (
            "<html><head>"
            '<meta property="og:title" content="Quan An Ngon">'
            '<meta property="og:image" content="https://cdn.example/' + "a" * 1100 + '.jpg">'
            "</head></html>")
        result, _ = run(url, html)
        self.assertEqual(result["photo"], "")
        self.assertEqual(result["name"], "Quan An Ngon")

    def test_fetch_identifies_as_link_preview(self):
        response = mock.Mock()
        response.headers.get_content_type.return_value = "text/html"
        response.read.return_value = b"<title>x</title>"
        response.geturl.return_value = "https://example.com/final"
        opener = mock.Mock(return_value=response)
        opener.return_value.__enter__ = mock.Mock(return_value=response)
        opener.return_value.__exit__ = mock.Mock(return_value=False)
        with mock.patch.object(app.urllib.request, "urlopen", opener):
            text, final_url = app.fetch_html("https://example.com/a")
        self.assertEqual(text, "<title>x</title>")
        self.assertEqual(final_url, "https://example.com/final")
        request = opener.call_args[0][0]
        self.assertEqual(request.get_header("User-agent"), app.PREVIEW_UA)

    def test_fetch_http_error_is_unreadable(self):
        error = urllib.error.HTTPError(
            "https://example.com/a", 403, "Forbidden", {}, io.BytesIO(b""))
        with mock.patch.object(app.urllib.request, "urlopen",
                               side_effect=error):
            with self.assertRaises(app.Unreadable) as caught:
                app.fetch_html("https://example.com/a")
        self.assertIn("HTTP 403", str(caught.exception))

    def test_fetch_network_error_is_value_error(self):
        with mock.patch.object(app.urllib.request, "urlopen",
                               side_effect=urllib.error.URLError("down")):
            with self.assertRaises(ValueError):
                app.fetch_html("https://example.com/a")


if __name__ == "__main__":
    unittest.main()