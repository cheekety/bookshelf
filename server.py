#!/usr/bin/env python3
"""Bookshelf: a small self-hosted reading log.

Uses only the Python standard library. Data is kept in SQLite under DATA_DIR.
It can also read a Calibre library (read-only) to import books and covers.

Environment variables:
  BOOKSHELF_HOST        bind address           (default 0.0.0.0)
  BOOKSHELF_PORT        port                   (default 9090)
  BOOKSHELF_DATA        data directory         (default ./data)
  BOOKSHELF_PASSWORD    if set, HTTP Basic auth is required
  BOOKSHELF_USER        Basic auth username    (default "reader")
  CALIBRE_LIBRARY       path to a Calibre library folder (contains metadata.db)
  CALIBRE_READ_COLUMN   optional Calibre custom column (date type) holding the
                        date you finished a book, e.g. "read_date" or "#read"
"""
import base64
import datetime as dt
import hmac
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import threading
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
DATA = Path(os.environ.get("BOOKSHELF_DATA", ROOT / "data")).resolve()
COVERS = DATA / "covers"
DB_PATH = DATA / "bookshelf.db"
PASSWORD = os.environ.get("BOOKSHELF_PASSWORD", "")
USER = os.environ.get("BOOKSHELF_USER", "reader")
CALIBRE = os.environ.get("CALIBRE_LIBRARY", "").strip()
CALIBRE_READ_COLUMN = os.environ.get("CALIBRE_READ_COLUMN", "").strip().lstrip("#")
MAX_UPLOAD = 15 * 1024 * 1024
IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}

FIELDS = ("title", "author", "finished_on", "started_on", "rating", "notes", "tags", "cover_url")
_lock = threading.Lock()


# --------------------------------------------------------------------------- db
def db():
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def init_db():
    COVERS.mkdir(parents=True, exist_ok=True)
    with db() as con:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS books (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                title       TEXT NOT NULL,
                author      TEXT NOT NULL DEFAULT '',
                finished_on TEXT,
                started_on  TEXT,
                rating      INTEGER,
                notes       TEXT NOT NULL DEFAULT '',
                tags        TEXT NOT NULL DEFAULT '',
                cover_file  TEXT,
                cover_url   TEXT,
                calibre_id  INTEGER UNIQUE,
                created_at  TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
            );
            CREATE INDEX IF NOT EXISTS idx_books_finished ON books(finished_on);
            """
        )


def row_to_book(r):
    b = dict(r)
    if b.get("cover_file"):
        b["cover"] = f"/covers/{b['cover_file']}?v={b['updated_at'].replace(' ', 'T')}"
    elif b.get("cover_url"):
        b["cover"] = b["cover_url"]
    else:
        b["cover"] = None
    return b


def get_book(con, book_id):
    r = con.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    return row_to_book(r) if r else None


def clean(payload, partial=False):
    out = {}
    for k in FIELDS:
        if k not in payload:
            continue
        v = payload[k]
        if k == "rating":
            v = None if v in (None, "", 0, "0") else max(1, min(5, int(v)))
        elif k in ("finished_on", "started_on"):
            v = (v or "").strip() or None
            if v:
                dt.date.fromisoformat(v)  # raises ValueError if malformed
        elif k == "cover_url":
            v = (v or "").strip() or None
            if v and not re.match(r"^https?://", v):
                raise ValueError("cover_url must be http(s)")
        else:
            v = (v or "").strip() if k != "notes" else (v or "")
        out[k] = v
    if not partial and not out.get("title"):
        raise ValueError("title is required")
    if "title" in out and not out["title"]:
        raise ValueError("title cannot be empty")
    return out


def store_cover_bytes(book_id, data, content_type):
    ext = IMAGE_TYPES.get((content_type or "").split(";")[0].strip().lower())
    if not ext:
        if data[:3] == b"\xff\xd8\xff":
            ext = ".jpg"
        elif data[:8] == b"\x89PNG\r\n\x1a\n":
            ext = ".png"
        elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            ext = ".webp"
        elif data[:6] in (b"GIF87a", b"GIF89a"):
            ext = ".gif"
        else:
            raise ValueError("unsupported image type")
    for old in COVERS.glob(f"{book_id}.*"):
        old.unlink(missing_ok=True)
    name = f"{book_id}{ext}"
    (COVERS / name).write_bytes(data)
    return name


def fetch_remote_cover(book_id, url):
    """Download a cover URL so the shelf doesn't depend on remote hosts. Best-effort."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "bookshelf/1.0"})
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = resp.read(MAX_UPLOAD + 1)
            if len(data) > MAX_UPLOAD or len(data) < 200:  # Open Library returns a 1x1 gif for misses
                return None
            return store_cover_bytes(book_id, data, resp.headers.get("Content-Type"))
    except Exception:
        return None


# ---------------------------------------------------------------------- calibre
def calibre_db():
    if not CALIBRE:
        raise LookupError("CALIBRE_LIBRARY is not configured")
    path = Path(CALIBRE) / "metadata.db"
    if not path.exists():
        raise LookupError(f"metadata.db not found in {CALIBRE}")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    return con


def calibre_read_column(con):
    """Return the custom_column_N table name for CALIBRE_READ_COLUMN, if any."""
    if not CALIBRE_READ_COLUMN:
        return None
    r = con.execute(
        "SELECT id, datatype FROM custom_columns WHERE lower(label) = lower(?) OR lower(name) = lower(?)",
        (CALIBRE_READ_COLUMN, CALIBRE_READ_COLUMN),
    ).fetchone()
    if not r or r["datatype"] != "datetime":
        return None
    return f"custom_column_{int(r['id'])}"


CALIBRE_SELECT = """
    SELECT b.id, b.title, b.path, b.has_cover, b.pubdate,
           (SELECT group_concat(a.name, ' & ') FROM books_authors_link l
              JOIN authors a ON a.id = l.author WHERE l.book = b.id) AS author,
           (SELECT group_concat(t.name, ', ') FROM books_tags_link l
              JOIN tags t ON t.id = l.tag WHERE l.book = b.id) AS tags
           {read_col}
    FROM books b
"""


def calibre_query(con, where="", params=(), limit=60):
    col = calibre_read_column(con)
    read_col = f", (SELECT value FROM {col} c WHERE c.book = b.id) AS read_date" if col else ", NULL AS read_date"
    sql = CALIBRE_SELECT.format(read_col=read_col) + where + f" ORDER BY b.timestamp DESC LIMIT {int(limit)}"
    return [dict(r) for r in con.execute(sql, params).fetchall()]


def calibre_cover_path(book):
    if not book.get("has_cover"):
        return None
    p = (Path(CALIBRE) / book["path"] / "cover.jpg").resolve()
    if Path(CALIBRE).resolve() not in p.parents or not p.exists():
        return None
    return p


def calibre_date(value):
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(str(value).replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return str(value)[:10] or None


def import_calibre_book(con, cbook, finished_on=None):
    """Create or update a local book from a Calibre row. Returns the local id."""
    finished = finished_on or calibre_date(cbook.get("read_date"))
    existing = con.execute("SELECT id, finished_on FROM books WHERE calibre_id = ?", (cbook["id"],)).fetchone()
    if existing:
        book_id = existing["id"]
        con.execute(
            "UPDATE books SET title=?, author=?, finished_on=COALESCE(?, finished_on), updated_at=datetime('now') WHERE id=?",
            (cbook["title"], cbook.get("author") or "", finished, book_id),
        )
    else:
        cur = con.execute(
            "INSERT INTO books (title, author, finished_on, tags, calibre_id) VALUES (?,?,?,?,?)",
            (cbook["title"], cbook.get("author") or "", finished or dt.date.today().isoformat(),
             cbook.get("tags") or "", cbook["id"]),
        )
        book_id = cur.lastrowid
    src = calibre_cover_path(cbook)
    if src:
        for old in COVERS.glob(f"{book_id}.*"):
            old.unlink(missing_ok=True)
        shutil.copyfile(src, COVERS / f"{book_id}.jpg")
        con.execute("UPDATE books SET cover_file=?, updated_at=datetime('now') WHERE id=?", (f"{book_id}.jpg", book_id))
    return book_id


# ---------------------------------------------------------------------- http
class Handler(BaseHTTPRequestHandler):
    server_version = "Bookshelf/1.0"

    def log_message(self, fmt, *args):
        if os.environ.get("BOOKSHELF_QUIET") != "1":
            super().log_message(fmt, *args)

    # ---- helpers
    def send_json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_error_json(self, status, message):
        self.send_json({"error": message}, status)

    def send_file(self, path, cache="no-cache"):
        try:
            data = path.read_bytes()
        except OSError:
            return self.send_error_json(404, "not found")
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def read_body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_UPLOAD:
            raise ValueError("payload too large")
        return self.rfile.read(length) if length else b""

    def read_json(self):
        raw = self.read_body()
        return json.loads(raw or b"{}")

    def authorized(self):
        if not PASSWORD:
            return True
        h = self.headers.get("Authorization", "")
        if h.startswith("Basic "):
            try:
                user, _, pw = base64.b64decode(h[6:]).decode().partition(":")
            except Exception:
                return False
            return hmac.compare_digest(user, USER) and hmac.compare_digest(pw, PASSWORD)
        return False

    def dispatch(self):
        if not self.authorized():
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Bookshelf"')
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        url = urllib.parse.urlsplit(self.path)
        path = url.path
        query = urllib.parse.parse_qs(url.query)
        try:
            for method, pattern, fn in ROUTES:
                if method != self.command and not (method == "GET" and self.command == "HEAD"):
                    continue
                m = re.fullmatch(pattern, path)
                if m:
                    return fn(self, query, *m.groups())
            self.send_error_json(404, "not found")
        except (ValueError, json.JSONDecodeError) as e:
            self.send_error_json(400, str(e))
        except LookupError as e:
            self.send_error_json(404, str(e))
        except Exception as e:  # pragma: no cover
            self.log_error("error: %r", e)
            self.send_error_json(500, "internal error")

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = dispatch

    # ---- static
    def r_index(self, q):
        return self.send_file(STATIC / "index.html")

    def r_static(self, q, name):
        p = (STATIC / name).resolve()
        if STATIC not in p.parents:
            return self.send_error_json(404, "not found")
        return self.send_file(p)

    def r_cover(self, q, name):
        if not re.fullmatch(r"\d+\.(jpg|png|webp|gif)", name):
            return self.send_error_json(404, "not found")
        return self.send_file(COVERS / name, cache="public, max-age=31536000, immutable")

    # ---- books
    def r_list(self, q):
        with db() as con:
            rows = con.execute(
                "SELECT * FROM books ORDER BY finished_on IS NULL, finished_on DESC, id DESC"
            ).fetchall()
        self.send_json([row_to_book(r) for r in rows])

    def r_get(self, q, book_id):
        with db() as con:
            b = get_book(con, int(book_id))
        if not b:
            raise LookupError("book not found")
        self.send_json(b)

    def r_create(self, q):
        data = clean(self.read_json())
        data.setdefault("finished_on", dt.date.today().isoformat())
        with _lock, db() as con:
            cols = ", ".join(data)
            cur = con.execute(f"INSERT INTO books ({cols}) VALUES ({', '.join('?' * len(data))})", tuple(data.values()))
            book_id = cur.lastrowid
            if data.get("cover_url"):
                name = fetch_remote_cover(book_id, data["cover_url"])
                if name:
                    con.execute("UPDATE books SET cover_file=? WHERE id=?", (name, book_id))
            b = get_book(con, book_id)
        self.send_json(b, 201)

    def r_update(self, q, book_id):
        book_id = int(book_id)
        data = clean(self.read_json(), partial=True)
        with _lock, db() as con:
            current = get_book(con, book_id)
            if not current:
                raise LookupError("book not found")
            if data:
                sets = ", ".join(f"{k} = ?" for k in data)
                con.execute(f"UPDATE books SET {sets}, updated_at = datetime('now') WHERE id = ?", (*data.values(), book_id))
            if data.get("cover_url") and data["cover_url"] != current.get("cover_url"):
                name = fetch_remote_cover(book_id, data["cover_url"])
                if name:
                    con.execute("UPDATE books SET cover_file=?, updated_at=datetime('now') WHERE id=?", (name, book_id))
            b = get_book(con, book_id)
        self.send_json(b)

    def r_delete(self, q, book_id):
        book_id = int(book_id)
        with _lock, db() as con:
            con.execute("DELETE FROM books WHERE id = ?", (book_id,))
        for f in COVERS.glob(f"{book_id}.*"):
            f.unlink(missing_ok=True)
        self.send_json({"ok": True})

    def r_upload_cover(self, q, book_id):
        book_id = int(book_id)
        data = self.read_body()
        if not data:
            raise ValueError("empty upload")
        with _lock, db() as con:
            if not get_book(con, book_id):
                raise LookupError("book not found")
            name = store_cover_bytes(book_id, data, self.headers.get("Content-Type"))
            con.execute("UPDATE books SET cover_file=?, updated_at=datetime('now') WHERE id=?", (name, book_id))
            b = get_book(con, book_id)
        self.send_json(b)

    def r_delete_cover(self, q, book_id):
        book_id = int(book_id)
        with _lock, db() as con:
            con.execute("UPDATE books SET cover_file=NULL, cover_url=NULL, updated_at=datetime('now') WHERE id=?", (book_id,))
            b = get_book(con, book_id)
        for f in COVERS.glob(f"{book_id}.*"):
            f.unlink(missing_ok=True)
        self.send_json(b)

    def r_export(self, q):
        with db() as con:
            rows = [row_to_book(r) for r in con.execute("SELECT * FROM books ORDER BY finished_on").fetchall()]
        body = json.dumps(rows, indent=2).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Disposition", 'attachment; filename="bookshelf-export.json"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    # ---- calibre
    def r_config(self, q):
        status = {"calibre": False, "calibre_read_column": None}
        if CALIBRE:
            try:
                with calibre_db() as con:
                    status["calibre"] = True
                    status["calibre_read_column"] = CALIBRE_READ_COLUMN if calibre_read_column(con) else None
            except Exception as e:
                status["calibre_error"] = str(e)
        self.send_json(status)

    def r_calibre_search(self, q):
        term = (q.get("q") or [""])[0].strip()
        con = calibre_db()
        try:
            if term:
                like = f"%{term}%"
                rows = calibre_query(
                    con,
                    "WHERE b.title LIKE ? OR EXISTS (SELECT 1 FROM books_authors_link l JOIN authors a ON a.id=l.author "
                    "WHERE l.book=b.id AND a.name LIKE ?)",
                    (like, like),
                )
            else:
                rows = calibre_query(con)
        finally:
            con.close()
        with db() as local:
            imported = {r[0]: r[1] for r in local.execute("SELECT calibre_id, id FROM books WHERE calibre_id IS NOT NULL")}
        for r in rows:
            r["read_date"] = calibre_date(r.get("read_date"))
            r["local_id"] = imported.get(r["id"])
            r["cover"] = f"/api/calibre/cover/{r['id']}" if r.get("has_cover") else None
        self.send_json(rows)

    def r_calibre_cover(self, q, cid):
        con = calibre_db()
        try:
            rows = calibre_query(con, "WHERE b.id = ?", (int(cid),), limit=1)
        finally:
            con.close()
        p = calibre_cover_path(rows[0]) if rows else None
        if not p:
            return self.send_error_json(404, "no cover")
        return self.send_file(p, cache="public, max-age=3600")

    def r_calibre_import(self, q):
        payload = self.read_json()
        ids = payload.get("ids") or []
        finished_on = (payload.get("finished_on") or "").strip() or None
        if finished_on:
            dt.date.fromisoformat(finished_on)
        con = calibre_db()
        try:
            marks = ",".join("?" * len(ids)) or "NULL"
            rows = calibre_query(con, f"WHERE b.id IN ({marks})", tuple(int(i) for i in ids), limit=10000)
        finally:
            con.close()
        with _lock, db() as local:
            out = [import_calibre_book(local, r, finished_on) for r in rows]
            books = [get_book(local, i) for i in out]
        self.send_json(books)

    def r_calibre_sync(self, q):
        """Import every Calibre book that has the read-date column filled in."""
        con = calibre_db()
        try:
            col = calibre_read_column(con)
            if not col:
                raise ValueError("CALIBRE_READ_COLUMN is not set or is not a Date column in Calibre")
            rows = calibre_query(con, f"WHERE EXISTS (SELECT 1 FROM {col} c WHERE c.book = b.id)", limit=100000)
        finally:
            con.close()
        with _lock, db() as local:
            ids = [import_calibre_book(local, r) for r in rows]
        self.send_json({"synced": len(ids)})


ROUTES = [
    ("GET", r"/", Handler.r_index),
    ("GET", r"/static/([\w.\-]+)", Handler.r_static),
    ("GET", r"/covers/([\w.]+)", Handler.r_cover),
    ("GET", r"/api/config", Handler.r_config),
    ("GET", r"/api/books", Handler.r_list),
    ("POST", r"/api/books", Handler.r_create),
    ("GET", r"/api/export", Handler.r_export),
    ("GET", r"/api/books/(\d+)", Handler.r_get),
    ("PUT", r"/api/books/(\d+)", Handler.r_update),
    ("PATCH", r"/api/books/(\d+)", Handler.r_update),
    ("DELETE", r"/api/books/(\d+)", Handler.r_delete),
    ("POST", r"/api/books/(\d+)/cover", Handler.r_upload_cover),
    ("DELETE", r"/api/books/(\d+)/cover", Handler.r_delete_cover),
    ("GET", r"/api/calibre/search", Handler.r_calibre_search),
    ("GET", r"/api/calibre/cover/(\d+)", Handler.r_calibre_cover),
    ("POST", r"/api/calibre/import", Handler.r_calibre_import),
    ("POST", r"/api/calibre/sync", Handler.r_calibre_sync),
]


def main():
    init_db()
    host = os.environ.get("BOOKSHELF_HOST", "0.0.0.0")
    port = int(os.environ.get("BOOKSHELF_PORT", "9090"))
    httpd = ThreadingHTTPServer((host, port), Handler)
    print(f"Bookshelf on http://{host}:{port}  data={DATA}  calibre={CALIBRE or 'off'}"
          f"  auth={'on' if PASSWORD else 'off'}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
