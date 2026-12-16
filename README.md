# Bookshelf

A small self-hosted dashboard for the books you've read: a **timeline of covers** grouped by year and month, and a detail view for every book with **title, author, date finished, rating, tags and a notes/summary section** (autosaves, light Markdown).

- Zero dependencies: one Python file (standard library only) and a static frontend
- Data lives in a single SQLite file and a `covers/` folder under `data/`, easy to back up
- Optional **Calibre** integration: browse your library, add books with their cover in one click, or sync every book that has a "read date" set in Calibre
- Cover from file upload, image URL, or an Open Library search when adding a book
- Optional login (HTTP Basic auth), light/dark mode, mobile friendly, JSON export at `/api/export`

## Run with Docker (recommended)

```bash
docker compose up -d --build
# open http://your-server:9090
```

Edit `docker-compose.yml` first and set `BOOKSHELF_PASSWORD`. Your shelf is stored in `./data`.

## Run without Docker

```bash
python3 server.py                     # Python 3.9+
BOOKSHELF_PORT=9000 BOOKSHELF_PASSWORD=secret python3 server.py
```

## Configuration

| Variable | Default | Meaning |
|---|---|---|
| `BOOKSHELF_PORT` | `9090` | Port to listen on |
| `BOOKSHELF_HOST` | `0.0.0.0` | Bind address |
| `BOOKSHELF_DATA` | `./data` | Where the database and covers are stored |
| `BOOKSHELF_PASSWORD` | *(empty)* | If set, a login is required |
| `BOOKSHELF_USER` | `reader` | Login username |
| `CALIBRE_LIBRARY` | *(empty)* | Path to your Calibre library folder (the one containing `metadata.db`) |
| `CALIBRE_READ_COLUMN` | *(empty)* | Lookup name of a Calibre custom column of type **Date** that holds when you finished a book |

## Linking Calibre (later)

Bookshelf reads the Calibre library **read-only**; it never modifies it. When your library is on the server:

1. In `docker-compose.yml`, uncomment the Calibre volume and point it at your library, e.g.
   `- /srv/calibre/library:/calibre:ro`, and set `CALIBRE_LIBRARY: /calibre`.
2. Restart: `docker compose up -d`. A **Calibre** button appears in the header.
3. Search your library and click **Add to shelf**; the cover is copied, and you choose the finished date.

**Optional, automatic dates:** in Calibre go to *Preferences → Add your own columns*, create a column with lookup name `read_date` and type *Date*. Fill it in for books you've read, set `CALIBRE_READ_COLUMN: read_date`, and click **Sync read dates** to import them all at once (rerun any time; your notes are never overwritten).

This works alongside `calibre-server` or Calibre-Web pointing at the same library.

## Reverse proxy

Put it behind your existing proxy for HTTPS, e.g. Caddy:

```
books.example.com {
    reverse_proxy 127.0.0.1:9090
}
```

If your proxy already handles authentication, you can leave `BOOKSHELF_PASSWORD` empty.

## Backup

Copy the `data/` folder (`bookshelf.db` + `covers/`). You can also download everything as JSON from `/api/export`.
