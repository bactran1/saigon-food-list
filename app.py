import base64
import binascii
import hmac
import json
import os
import sqlite3
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parent
DB = Path(os.getenv("DATA_DIR", str(ROOT / "data"))) / "trip.sqlite3"
PASSWORD = os.getenv("APP_PASSWORD", "")
PLACES = json.loads((ROOT / "places.json").read_text(encoding="utf-8"))
IDS = {place["id"] for place in PLACES}
STATIC = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css"), "/dish.svg": ("dish.svg", "image/svg+xml"),
          "/favicon.svg": ("favicon.svg", "image/svg+xml")}


def connect():
    return sqlite3.connect(DB, timeout=10)


def init():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE IF NOT EXISTS custom (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
        db.execute("""CREATE TABLE IF NOT EXISTS trip (
            id TEXT PRIMARY KEY, saved INTEGER NOT NULL DEFAULT 0,
            visited INTEGER NOT NULL DEFAULT 0, rating INTEGER NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT '')""")


def read_field(data, key, limit, required=False):
    value = data.get(key, "")
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f"Invalid {key}")
    return value.strip()


class Handler(BaseHTTPRequestHandler):
    def send(self, status, payload, mime="application/json", challenge=False):
        if mime == "application/json":
            payload = json.dumps(payload, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; img-src 'self' https:; "
            "style-src 'self' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
            "frame-ancestors 'none'; base-uri 'none'")
        if challenge:
            self.send_header("WWW-Authenticate", 'Basic realm="Saigon Food List", charset="UTF-8"')
        self.end_headers()
        self.wfile.write(payload)

    def allowed(self):
        if not PASSWORD:
            return True
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        try:
            valid = scheme.lower() == "basic" and hmac.compare_digest(
                base64.b64decode(token, validate=True), f"trip:{PASSWORD}".encode())
        except (ValueError, binascii.Error):
            valid = False
        if not valid:
            self.send(401, {"error": "Sign in to open the trip"}, challenge=True)
        return valid

    def do_GET(self):
        if self.path == "/health":
            self.send(200, {"ok": True})
        elif not self.allowed():
            return
        elif self.path == "/api/trip":
            with connect() as db:
                custom = [json.loads(row[0]) for row in db.execute("SELECT data FROM custom")]
                state = {row[0]: dict(zip(("saved", "visited", "rating", "notes"), row[1:]))
                         for row in db.execute("SELECT id, saved, visited, rating, notes FROM trip")}
            self.send(200, {"places": PLACES + custom, "state": state})
        elif self.path in STATIC:
            name, mime = STATIC[self.path]
            self.send(200, (ROOT / "web" / name).read_bytes(), mime)
        else:
            self.send(404, {"error": "Page not found"})

    def do_POST(self):
        if not self.allowed():
            return
        if self.headers.get_content_type() != "application/json":
            self.send(415, {"error": "Expected JSON"})
            return
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 12000:
                raise ValueError("Invalid request size")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError("Expected a JSON object")
            if self.path == "/api/places":
                place = {"id": uuid4().hex, "name": read_field(data, "name", 120, True)}
                for key, limit in {"area": 100, "category": 60, "order": 180,
                                   "summary": 500, "source": 500, "photo": 500}.items():
                    place[key] = read_field(data, key, limit, key in ("area", "category"))
                for key in ("source", "photo"):
                    if place[key] and not place[key].startswith("https://"):
                        raise ValueError("Links must start with https://")
                with connect() as db:
                    db.execute("INSERT INTO custom VALUES (?, ?)", (place["id"], json.dumps(place)))
                    db.execute("INSERT INTO trip(id, saved) VALUES (?, 1)", (place["id"],))
                self.send(201, {"id": place["id"]})
            elif self.path == "/api/state":
                place_id = read_field(data, "id", 100, True)
                field = data.get("field")
                value = data.get("value")
                if field in ("saved", "visited"):
                    if type(value) is not bool:
                        raise ValueError("Invalid checklist value")
                elif field == "rating":
                    if type(value) is not int or not 0 <= value <= 5:
                        raise ValueError("Rating must be 0 to 5")
                elif field == "notes":
                    value = read_field(data, "value", 1500)
                else:
                    raise ValueError("Unknown checklist field")
                with connect() as db:
                    if place_id not in IDS and not db.execute("SELECT 1 FROM custom WHERE id = ?", (place_id,)).fetchone():
                        raise ValueError("Unknown place")
                    db.execute("INSERT INTO trip(id) VALUES (?) ON CONFLICT DO NOTHING", (place_id,))
                    db.execute(f"UPDATE trip SET {field} = ? WHERE id = ?", (value, place_id))
                self.send(200, {"ok": True})
            else:
                self.send(404, {"error": "Page not found"})
        except (ValueError, UnicodeError) as err:
            self.send(400, {"error": str(err)})
        except sqlite3.Error:
            self.send(503, {"error": "Could not save. Try again."})


if __name__ == "__main__":
    init()
    ThreadingHTTPServer(("0.0.0.0", int(os.getenv("PORT", "8080"))), Handler).serve_forever()
