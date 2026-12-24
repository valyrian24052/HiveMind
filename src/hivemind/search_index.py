"""A local search index of one project's event log: .hivemind/index.sqlite.

A cache, never the record. events.jsonl stays the source of truth: the index
is built from it, follows it as it grows, and is rebuilt from scratch when
the log shrinks or is rewritten (hm forget, hm edit), when the schema
changes, or when the file turns up in another folder. Deleting index.sqlite
loses nothing. It holds this project's events only, and nothing in it leaves
the machine.

It keeps two things: an SQLite FTS5 full-text table (BM25 ranking) and the
cached vectors of semantic search. Everything here fails soft. Without FTS5
(some Python builds lack it), without sqlite3, or when the file is locked or
unreadable, keyword search scans the log as it always did and semantic search
computes its vectors in memory.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

try:
    import sqlite3
except ImportError:  # pragma: no cover - a Python built without sqlite3
    sqlite3 = None  # type: ignore[assignment]

from hivemind import semantic
from hivemind.models import Event
from hivemind.storage import EVENTS_FILE

INDEX_FILE = "index.sqlite"
# Bump when the tables change: an index with another version is rebuilt.
SCHEMA_VERSION = 1
BUSY_TIMEOUT_SECONDS = 2.0
# bm25() weights for summary, notes, location, files and the unsearched id.
COLUMN_WEIGHTS = "4.0, 1.0, 2.0, 1.5, 0.0"
MAX_TERMS = 12
PREFIX_MIN_CHARS = 3

_BOM = b"\xef\xbb\xbf"
_EMPTY = hashlib.sha1(b"").hexdigest()
_TERM = re.compile(r"\w+")

_fts5: bool | None = None


def fts5_available() -> bool:
    """True when this Python's SQLite has the FTS5 full-text module."""
    global _fts5
    if _fts5 is None:
        _fts5 = False
        if sqlite3 is not None:
            try:
                probe = sqlite3.connect(":memory:")
                try:
                    probe.execute("CREATE VIRTUAL TABLE probe USING fts5(text)")
                    _fts5 = True
                finally:
                    probe.close()
            except sqlite3.Error:
                pass
    return _fts5


def index_path(mem_dir: Path) -> Path:
    return mem_dir / INDEX_FILE


def fts_query(query: str) -> str | None:
    """`query` as an FTS5 expression: every word must match, in any order.

    Each word is quoted, so nothing in the query is read as FTS5 syntax.
    Words of three letters or more also match as a word start: "auth"
    finds "authentication". None when the query has no words.
    """
    terms = [
        term for term in _TERM.findall(query.casefold())
        if any(ch.isalnum() for ch in term)
    ][:MAX_TERMS]
    if not terms:
        return None
    return " ".join(
        f'"{term}"' + ("*" if len(term) >= PREFIX_MIN_CHARS else "") for term in terms
    )


# ── opening, checking and syncing ───────────────────────────────────────


def _schema(fts: bool) -> str:
    return f"{SCHEMA_VERSION}/{semantic.VERSION}/{'fts5' if fts else 'plain'}"


def _owner(mem_dir: Path) -> str:
    """The folder an index belongs to. A copied or moved one is rebuilt."""
    return os.path.normcase(str(mem_dir.resolve()))


def _connect(path: Path):
    conn = sqlite3.connect(str(path), timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None)
    try:
        # A cache: no journal file next to it and no fsync. A crash can leave
        # it corrupt, and a corrupt index is rebuilt. secure_delete zeroes
        # what a rebuild drops, so a forgotten event leaves no trace here.
        conn.execute("PRAGMA journal_mode=MEMORY")
        conn.execute("PRAGMA synchronous=OFF")
        conn.execute("PRAGMA secure_delete=ON")
    except BaseException:
        conn.close()
        raise
    return conn


def _meta(conn) -> dict[str, str]:
    return dict(conn.execute("SELECT key, value FROM meta").fetchall())


def _put(conn, **values) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
        [(key, str(value)) for key, value in values.items()],
    )


def _rollback(conn) -> None:
    if conn.in_transaction:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass


def _create_events_table(conn) -> None:
    columns = "summary, notes, location, files, eid UNINDEXED"
    try:
        conn.execute(
            f"CREATE VIRTUAL TABLE events USING fts5({columns}, "
            "tokenize='unicode61 remove_diacritics 2')"
        )
    except sqlite3.OperationalError:  # SQLite before 3.27
        conn.execute(f"CREATE VIRTUAL TABLE events USING fts5({columns})")


def _schema_ok(conn, fts: bool, owner: str) -> bool:
    try:
        meta = _meta(conn)
    except sqlite3.OperationalError:  # a new, empty file
        return False
    return meta.get("schema") == _schema(fts) and meta.get("owner") == owner


def _reset(conn, fts: bool, owner: str, force: bool = False) -> None:
    """Start the index again, empty, for this folder and this schema."""
    try:
        rebuilds = int(_meta(conn).get("rebuilds", "-1")) + 1
    except (sqlite3.Error, ValueError):
        rebuilds = 0
    conn.execute("BEGIN IMMEDIATE")
    try:
        if not force and _schema_ok(conn, fts, owner):
            conn.execute("COMMIT")  # another process got there first
            return
        for table in ("events", "vectors", "meta"):
            conn.execute(f"DROP TABLE IF EXISTS {table}")
        conn.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute(
            "CREATE TABLE vectors (key TEXT PRIMARY KEY, slots BLOB NOT NULL, "
            "vals BLOB NOT NULL)"
        )
        if fts:
            _create_events_table(conn)
        _put(
            conn, schema=_schema(fts), owner=owner, offset=0, count=0, tail=0,
            prefix=_EMPTY, size=-1, mtime=-1, rebuilds=rebuilds,
        )
        conn.execute("COMMIT")
    except BaseException:
        _rollback(conn)
        raise


def _wipe(conn, fts: bool) -> None:
    """Drop every indexed event, keeping the schema. Called in a transaction."""
    conn.execute("DELETE FROM vectors")
    if fts:
        # DROP, not DELETE: FTS5 keeps deleted terms in its segments until a
        # merge, and a forgotten event must not linger in the cache.
        conn.execute("DROP TABLE events")
        _create_events_table(conn)


def _stat(path: Path) -> tuple[int, int]:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return 0, 0
    return stat.st_size, stat.st_mtime_ns


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b""


def _parse(raw: bytes) -> Event | None:
    text = raw.decode("utf-8", errors="replace").strip()
    if not text:
        return None
    try:
        data = json.loads(text)
        return Event.from_dict(data) if isinstance(data, dict) else None
    except Exception:  # read_events reports a bad line; the index skips it
        return None


def _index(conn, data: bytes, offset: int, count: int, fts: bool) -> tuple[int, int, int]:
    """Index the events after byte `offset`. Returns (offset, count, tail).

    Positions follow read_events: blank lines are skipped, and the n-th event
    of the log is row n. Only whole lines move `offset` on. A last line with
    no newline yet is indexed provisionally (tail=1) and indexed again on the
    next sync, in case it was still being written.
    """
    start = len(_BOM) if offset == 0 and data.startswith(_BOM) else offset
    end = data.rfind(b"\n", start) + 1
    rows: list[tuple[int, Event]] = []
    if end > start:
        for raw in data[start:end].split(b"\n"):
            event = _parse(raw)
            if event is not None:
                rows.append((count, event))
                count += 1
        offset = end
    tail = 0
    rest = data[max(start, end):]
    if rest.strip():
        event = _parse(rest)
        if event is not None:
            rows.append((count, event))
            tail = 1
    if fts and rows:
        conn.executemany(
            "INSERT INTO events(rowid, summary, notes, location, files, eid) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                (seq, e.summary, e.notes or "", e.location or "", " ".join(e.files), e.id)
                for seq, e in rows
            ],
        )
    return offset, count, tail


def _number(meta: dict[str, str], key: str) -> int:
    """A counter from the meta table; -1 when it is missing or garbled."""
    try:
        return int(meta.get(key, "0"))
    except ValueError:
        return -1


def _sync(conn, events_file: Path, fts: bool) -> None:
    """Bring the index level with the log: append what is new, or rebuild."""
    size, mtime = _stat(events_file)
    meta = _meta(conn)
    if meta.get("size") == str(size) and meta.get("mtime") == str(mtime):
        return
    conn.execute("BEGIN IMMEDIATE")
    try:
        meta = _meta(conn)  # another process may have synced meanwhile
        size, mtime = _stat(events_file)  # before reading, never after
        data = _read(events_file)
        offset, count, tail = (_number(meta, key) for key in ("offset", "count", "tail"))
        rebuilds = max(0, _number(meta, "rebuilds"))
        if (
            min(offset, count, tail) < 0
            or offset > len(data)
            or hashlib.sha1(data[:offset]).hexdigest() != meta.get("prefix")
        ):
            # Shrunk or rewritten: what was indexed is no longer the log.
            _wipe(conn, fts)
            if offset or count or tail:
                rebuilds += 1
            offset = count = tail = 0
        elif tail and fts:
            conn.execute("DELETE FROM events WHERE rowid >= ?", (count,))
        offset, count, tail = _index(conn, data, offset, count, fts)
        _put(
            conn, offset=offset, count=count, tail=tail,
            prefix=hashlib.sha1(data[:offset]).hexdigest(),
            # A log that changed while it was read is looked at again next time.
            size=size if len(data) == size else -1, mtime=mtime,
            rebuilds=rebuilds,
        )
        conn.execute("COMMIT")
    except BaseException:
        _rollback(conn)
        raise


def _keep_out_of_git(mem_dir: Path) -> None:
    """A shared project commits parts of .hivemind/, never this cache."""
    from hivemind.storage import ensure_gitignore_entry, is_local_only

    root = mem_dir.parent
    try:
        if not is_local_only(root):
            ensure_gitignore_entry(root)
    except OSError:
        pass


def _busy(exc: Exception) -> bool:
    """A lock held by another process: wait for the next call, never repair."""
    name = getattr(exc, "sqlite_errorname", "")
    text = str(exc).lower()
    return name in ("SQLITE_BUSY", "SQLITE_LOCKED") or "locked" in text or "busy" in text


def _prepare(path: Path, mem_dir: Path, fts: bool, rebuild: bool):
    conn = _connect(path)
    try:
        if rebuild or not _schema_ok(conn, fts, _owner(mem_dir)):
            _reset(conn, fts, _owner(mem_dir), force=rebuild)
        _sync(conn, mem_dir / EVENTS_FILE, fts)
    except BaseException:
        conn.close()
        raise
    return conn


def _open(mem_dir: Path, rebuild: bool):
    if sqlite3 is None:
        return None
    fts = fts5_available()
    path = index_path(mem_dir)
    created = not path.exists()
    try:
        conn = _prepare(path, mem_dir, fts, rebuild)
    except sqlite3.DatabaseError as exc:
        if _busy(exc):
            raise
        # Not a database any more, or tables this Python cannot drop (an FTS5
        # index opened without FTS5): start a new file.
        path.unlink(missing_ok=True)
        conn = _prepare(path, mem_dir, fts, False)
    if created:
        _keep_out_of_git(mem_dir)
    return conn


@contextmanager
def opened(mem_dir: Path, rebuild: bool = False) -> Iterator[sqlite3.Connection | None]:
    """This project's index, level with its log, or None if it cannot open.

    The connection is closed on the way out, so the file is never held open
    between calls: on Windows an open handle would stop `hm init --undo`
    from deleting the folder.
    """
    try:
        conn = _open(mem_dir, rebuild)
    except Exception:
        conn = None
    try:
        yield conn
    finally:
        if conn is not None:
            conn.close()


def discard(mem_dir: Path) -> None:
    """Throw this project's index away; the next search builds a new one.

    For anything that rewrites the log to remove text (hm forget): the index
    would drop the text on its next sync anyway, this does it now.
    """
    try:
        index_path(mem_dir).unlink(missing_ok=True)
        return
    except OSError:
        pass  # open in another process (Windows): rebuild it in place
    with opened(mem_dir, rebuild=True):
        pass


# ── queries ──────────────────────────────────────────────────────────────


def _corrupt(exc: Exception) -> bool:
    """Damage found mid-query (a crash while writing): the file must go."""
    return type(exc) is sqlite3.DatabaseError


def keyword_hits(mem_dir: Path, query: str) -> dict[int, tuple[str, float]] | None:
    """BM25 relevance of the events that contain every word of `query`.

    Keys are positions in the log (0 is the first event), values are the
    event id and a relevance, higher is better. None when the index cannot
    answer, and the caller scans the log instead.
    """
    if not fts5_available():
        return None
    match = fts_query(query)
    rows = None
    damaged = False
    with opened(mem_dir) as conn:
        if conn is None:
            return None
        if match is None:
            return {}
        try:
            rows = conn.execute(
                f"SELECT rowid, eid, bm25(events, {COLUMN_WEIGHTS}) FROM events "
                "WHERE events MATCH ?",
                (match,),
            ).fetchall()
        except sqlite3.Error as exc:
            damaged = _corrupt(exc)
    if rows is None:
        if damaged:
            discard(mem_dir)
        return None
    return {seq: (eid, -score) for seq, eid, score in rows}


def vectors_for(mem_dir: Path, texts: list[str]) -> list[semantic.Vector]:
    """Semantic vectors for `texts`: cached ones from the index, new ones stored."""
    keys = [semantic.cache_key(text) for text in texts]
    found: dict[str, semantic.Vector] = {}
    damaged = False
    with opened(mem_dir) as conn:
        if conn is not None:
            try:
                wanted = set(keys)
                for key, slots, vals in conn.execute("SELECT key, slots, vals FROM vectors"):
                    if key in wanted:
                        found[key] = semantic.unpack(slots, vals)
            except (sqlite3.Error, ValueError) as exc:
                found = {}
                damaged = isinstance(exc, ValueError) or _corrupt(exc)
                conn = None  # compute everything in memory this time
        fresh = {
            key: semantic.vectorize(text)
            for key, text in zip(keys, texts)
            if key not in found
        }
        if conn is not None and fresh:
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.executemany(
                    "INSERT OR REPLACE INTO vectors(key, slots, vals) VALUES (?, ?, ?)",
                    [(key, *semantic.pack(vector)) for key, vector in fresh.items()],
                )
                conn.execute("COMMIT")
            except sqlite3.Error:
                _rollback(conn)
    if damaged:
        discard(mem_dir)
    found.update(fresh)
    return [found[key] for key in keys]
