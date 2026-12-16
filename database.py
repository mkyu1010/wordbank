"""MySQL-compatible persistence layer for WordBank.

Uses the managed database supplied through DATABASE_URL (MySQL protocol / TiDB).
Connections are pooled, idle connections are closed well before the server's
~340 second idle cut-off, and lost connections are retried by the caller layer.
"""
import csv
import os
import secrets
import threading
import time
import urllib.parse as up
from pathlib import Path

import pymysql
from pymysql.cursors import DictCursor
from pymysql.err import InterfaceError, OperationalError, ProgrammingError

ROOT = Path(__file__).parent
SEED_DIR = ROOT / 'data' / 'seed'
SEED_VERSION = '2026-12-16.v2'

LOST_CONNECTION = (2006, 2013, 2014, 2055)


def _params():
    url = os.environ.get('DATABASE_URL')
    if not url:
        raise RuntimeError('DATABASE_URL is not set')
    p = up.urlsplit(url)
    query = up.parse_qs(p.query)
    kw: dict = dict(
        host=p.hostname or '127.0.0.1',
        port=p.port or 3306,
        user=up.unquote(p.username or ''),
        password=up.unquote(p.password or ''),
        database=(p.path or '/').lstrip('/'),
        charset='utf8mb4',
        cursorclass=DictCursor,
        autocommit=False,
        connect_timeout=10,
        read_timeout=30,
        write_timeout=30,
    )
    if 'ssl' in query or kw['port'] == 4000:
        # Managed DB requires TLS. Encrypted transport; certificate verification
        # is disabled because the managed endpoint certificate is not exposed.
        kw['ssl'] = {'check_hostname': False}
    return kw


class _Pool:
    """Small thread-safe connection pool."""

    def __init__(self, size=8, idle=120):
        self.size = size
        self.idle = idle
        self._idle = []
        self._lock = threading.Lock()

    def acquire(self):
        while True:
            conn = None
            with self._lock:
                while self._idle:
                    c, t = self._idle.pop()
                    if time.time() - t < self.idle:
                        conn = c
                        break
                    try:
                        c.close()
                    except Exception:
                        pass
            if conn is None:
                return self._open()
            try:
                conn.ping(reconnect=False)
                return conn
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass

    def _open(self):
        last = None
        for i in range(3):
            try:
                return pymysql.connect(**_params())
            except (OperationalError, InterfaceError, OSError) as e:  # transient connect failures
                last = e
                time.sleep(0.5 * (i + 1))
        raise last

    def release(self, conn):
        if conn is None:
            return
        try:
            conn.rollback()
        except Exception:
            try:
                conn.close()
            except Exception:
                pass
            return
        with self._lock:
            if len(self._idle) < self.size:
                self._idle.append((conn, time.time()))
                return
        try:
            conn.close()
        except Exception:
            pass


_pool = _Pool()


def connect() -> pymysql.connections.Connection:
    return _pool.acquire()


def release(conn):
    _pool.release(conn)


SCHEMA = [
    "CREATE TABLE IF NOT EXISTS meta (k VARCHAR(64) PRIMARY KEY, v MEDIUMTEXT NOT NULL) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4",
    """CREATE TABLE IF NOT EXISTS users (
        id INT AUTO_INCREMENT PRIMARY KEY,
        name VARCHAR(40) NOT NULL UNIQUE,
        password VARCHAR(255) NOT NULL,
        level TINYINT NULL,
        levels VARCHAR(255) NULL,
        minutes INT NOT NULL DEFAULT 30,
        adaptive TINYINT NOT NULL DEFAULT 1,
        diag MEDIUMTEXT NULL,
        created DOUBLE NOT NULL,
        INDEX idx_users_created (created)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS meanings (
        id INT AUTO_INCREMENT PRIMARY KEY,
        owner_id INT NOT NULL DEFAULT 0,
        word VARCHAR(150) NOT NULL,
        meaning VARCHAR(500) NOT NULL,
        pos VARCHAR(8) NOT NULL DEFAULT '',
        example VARCHAR(500) NOT NULL DEFAULT '',
        translation VARCHAR(500) NOT NULL DEFAULT '',
        category VARCHAR(80) NOT NULL DEFAULT '',
        level TINYINT NOT NULL DEFAULT 3,
        kind VARCHAR(8) NOT NULL DEFAULT 'word',
        sense_note VARCHAR(200) NOT NULL DEFAULT '',
        mnemonic VARCHAR(300) NOT NULL DEFAULT '',
        synonym_group VARCHAR(64) NOT NULL DEFAULT '',
        confusable_group VARCHAR(64) NOT NULL DEFAULT '',
        UNIQUE KEY uq_meanings (word, meaning, owner_id),
        KEY idx_meanings_owner (owner_id),
        KEY idx_meanings_level (level),
        KEY idx_meanings_kind (kind)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS confusables (
        id INT AUTO_INCREMENT PRIMARY KEY,
        grp VARCHAR(64) NOT NULL,
        word VARCHAR(150) NOT NULL,
        meaning VARCHAR(500) NOT NULL,
        example VARCHAR(500) NOT NULL DEFAULT '',
        translation VARCHAR(500) NOT NULL DEFAULT '',
        note VARCHAR(300) NOT NULL DEFAULT '',
        UNIQUE KEY uq_confusables (grp, word)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS books (
        id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL,
        name VARCHAR(80) NOT NULL,
        created DOUBLE NOT NULL,
        INDEX idx_books_user (user_id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS book_items (
        book_id INT NOT NULL,
        meaning_id INT NOT NULL,
        PRIMARY KEY (book_id, meaning_id),
        KEY idx_book_items_meaning (meaning_id),
        CONSTRAINT fk_bi_book FOREIGN KEY (book_id) REFERENCES books(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS progress (
        user_id INT NOT NULL,
        meaning_id INT NOT NULL,
        d DOUBLE NOT NULL,
        s DOUBLE NOT NULL,
        last DOUBLE NOT NULL,
        due DOUBLE NOT NULL,
        failures INT NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, meaning_id),
        KEY idx_progress_due (user_id, due)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS logs (
        id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL,
        meaning_id INT NOT NULL,
        kind VARCHAR(8) NOT NULL DEFAULT 'study',
        g TINYINT NOT NULL,
        seconds DOUBLE NOT NULL,
        base_days DOUBLE NOT NULL,
        factor DOUBLE NOT NULL,
        scheduled_days DOUBLE NOT NULL,
        created DOUBLE NOT NULL,
        day CHAR(10) NOT NULL,
        previous MEDIUMTEXT NULL,
        edited TINYINT NOT NULL DEFAULT 0,
        UNIQUE KEY uq_logs (user_id, meaning_id, kind, day),
        KEY idx_logs_user_day (user_id, day, id),
        KEY idx_logs_meaning (user_id, meaning_id, id)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS tests (
        id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL,
        meaning_id INT NOT NULL,
        correct TINYINT NOT NULL,
        seconds DOUBLE NOT NULL,
        created DOUBLE NOT NULL,
        day CHAR(10) NOT NULL,
        KEY idx_tests_user (user_id, day)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS plans (
        user_id INT NOT NULL,
        day CHAR(10) NOT NULL,
        items MEDIUMTEXT NOT NULL,
        PRIMARY KEY (user_id, day)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
    """CREATE TABLE IF NOT EXISTS login_attempts (
        id INT AUTO_INCREMENT PRIMARY KEY,
        k VARCHAR(80) NOT NULL,
        at DOUBLE NOT NULL,
        KEY idx_attempts (k, at)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4""",
]


def _read_csv(name):
    path = SEED_DIR / name
    if not path.exists():
        return []
    with open(path, encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def _clip(value, n):
    return (value or '').strip()[:n]


def _lvl(value, default=3):
    try:
        return max(1, min(5, int(value)))
    except (TypeError, ValueError):
        return default


VOCAB_SQL = """INSERT INTO meanings(owner_id,word,meaning,pos,example,translation,category,level,kind,sense_note,mnemonic,synonym_group,confusable_group)
    VALUES (0,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
    ON DUPLICATE KEY UPDATE pos=VALUES(pos), example=VALUES(example), translation=VALUES(translation),
    category=VALUES(category), level=VALUES(level), kind=VALUES(kind), sense_note=VALUES(sense_note),
    mnemonic=VALUES(mnemonic), synonym_group=VALUES(synonym_group), confusable_group=VALUES(confusable_group)"""


def _seed(conn):
    cur = conn.cursor()
    cur.execute("SELECT v FROM meta WHERE k='seed_version'")
    row = cur.fetchone()
    if row and row['v'] == SEED_VERSION:
        return

    # A new seed version replaces the built-in library. Rows that no user has
    # referenced yet are removed; referenced rows are kept and upserted below so
    # that existing learning state (progress, logs, books) is never lost.
    cur.execute("""DELETE FROM meanings WHERE owner_id=0
        AND NOT EXISTS (SELECT 1 FROM progress p WHERE p.meaning_id=meanings.id)
        AND NOT EXISTS (SELECT 1 FROM logs l WHERE l.meaning_id=meanings.id)
        AND NOT EXISTS (SELECT 1 FROM book_items b WHERE b.meaning_id=meanings.id)""")
    cur.execute('DELETE FROM confusables')

    vocab = _read_csv('vocab.csv')
    if not vocab:  # safety fallback: the original 50-sense starter file
        with open(ROOT / 'data' / 'starter.csv', encoding='utf-8-sig', newline='') as f:
            vocab = [dict(r, pos='', sense_note='', mnemonic='', synonym_group='', confusable_group='')
                     for r in csv.DictReader(f)]
    rows, seen = [], set()
    for r in vocab:
        w = _clip(r.get('word'), 150).casefold()
        m = _clip(r.get('meaning'), 500)
        if not w or not m or (w, m) in seen:
            continue
        seen.add((w, m))
        rows.append((w, m, _clip(r.get('pos'), 8), _clip(r.get('example'), 500),
                     _clip(r.get('translation'), 500), _clip(r.get('category'), 80) or '기타',
                     _lvl(r.get('level')), 'word', _clip(r.get('sense_note'), 200),
                     _clip(r.get('mnemonic'), 300), _clip(r.get('synonym_group'), 64),
                     _clip(r.get('confusable_group'), 64)))
    for i in range(0, len(rows), 200):
        cur.executemany(VOCAB_SQL, rows[i:i + 200])

    idioms, seen = [], set()
    for r in _read_csv('idioms.csv'):
        i = _clip(r.get('idiom'), 150).casefold()
        m = _clip(r.get('meaning'), 500)
        if not i or not m or (i, m) in seen:
            continue
        seen.add((i, m))
        idioms.append((i, m, '', _clip(r.get('example'), 500), _clip(r.get('translation'), 500),
                       '숙어', _lvl(r.get('level')), 'idiom', _clip(r.get('note'), 200), '', '', ''))
    for i in range(0, len(idioms), 200):
        cur.executemany(VOCAB_SQL, idioms[i:i + 200])

    conf = []
    for r in _read_csv('confusables.csv'):
        g = _clip(r.get('group'), 64)
        w = _clip(r.get('word'), 150).casefold()
        if not g or not w:
            continue
        conf.append((g, w, _clip(r.get('meaning'), 500), _clip(r.get('example'), 500),
                     _clip(r.get('translation'), 500), _clip(r.get('note'), 300)))
    for i in range(0, len(conf), 200):
        cur.executemany("""INSERT INTO confusables(grp,word,meaning,example,translation,note) VALUES (%s,%s,%s,%s,%s,%s)
            ON DUPLICATE KEY UPDATE meaning=VALUES(meaning), example=VALUES(example),
            translation=VALUES(translation), note=VALUES(note)""", conf[i:i + 200])

    cur.execute("INSERT INTO meta(k,v) VALUES('seed_version',%s) ON DUPLICATE KEY UPDATE v=VALUES(v)", (SEED_VERSION,))
    conn.commit()
    print(f'[wordbank] seeded {len(rows)} vocabulary senses, {len(idioms)} idioms, {len(conf)} confusables', flush=True)


def init():
    """Create tables and load seed data once (idempotent, safe across restarts)."""
    conn = connect()
    try:
        cur = conn.cursor()
        try:
            cur.execute("SELECT v FROM meta WHERE k='seed_version'")
            row = cur.fetchone()
        except (ProgrammingError, OperationalError):
            row = None
        if row and row['v'] == SEED_VERSION:
            return  # already initialized: keep startup fast and never overwrite user edits
        conn.rollback()
        for stmt in SCHEMA:
            cur.execute(stmt)
        conn.commit()
        _seed(conn)
    finally:
        release(conn)


def get_or_create_secret():
    """Stable session secret persisted in the database (survives restarts/redeploys)."""
    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute("SELECT v FROM meta WHERE k='session_secret'")
        row = cur.fetchone()
        if row:
            return row['v']
        value = secrets.token_hex(32)
        try:
            cur.execute("INSERT INTO meta(k,v) VALUES('session_secret',%s)", (value,))
            conn.commit()
        except Exception:
            conn.rollback()
        cur.execute("SELECT v FROM meta WHERE k='session_secret'")
        return cur.fetchone()['v']
    finally:
        release(conn)
