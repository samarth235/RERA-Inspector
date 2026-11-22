"""PostgreSQL access layer (psycopg2 connection pool)."""
from __future__ import annotations

import os
import threading
from contextlib import contextmanager
from typing import Any, Iterator

import psycopg2
import psycopg2.extras
from psycopg2.pool import ThreadedConnectionPool

DSN = os.getenv("DATABASE_URL", "postgresql://rera:rera@localhost:5432/rera_inspector")

MAX_CONN = int(os.getenv("DB_POOL_SIZE", "10"))
_pool: ThreadedConnectionPool | None = None
_pool_lock = threading.Lock()
# psycopg2's pool raises when empty; FastAPI may run up to 40 requests at once, so extra
# requests wait here for a free connection instead of failing with "pool exhausted"
_slots = threading.BoundedSemaphore(MAX_CONN)


def pool() -> ThreadedConnectionPool:
    """One pool per process. Locked: FastAPI runs sync endpoints in threads, and a cold server
    receives several requests at once (a page load fires ~5 API calls)."""
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                _pool = ThreadedConnectionPool(1, MAX_CONN, DSN, options="-c search_path=rera,public")
    return _pool


@contextmanager
def cursor() -> Iterator[psycopg2.extras.RealDictCursor]:
    """Yield a dict cursor inside one transaction: commit on success, rollback on error."""
    if not _slots.acquire(timeout=30):
        raise TimeoutError("database busy: no free connection within 30 s")
    try:
        p = pool()
        conn = p.getconn()
    except Exception:
        _slots.release()
        raise
    broken = False
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            yield cur
        conn.commit()
    except (psycopg2.OperationalError, psycopg2.InterfaceError):
        broken = True            # dead connection (e.g. database restarted): drop it from the pool
        raise
    except Exception:
        conn.rollback()
        raise
    finally:
        p.putconn(conn, close=broken or conn.closed != 0)     # back to the pool it came from
        _slots.release()


def fetch_all(sql: str, params: Any = None) -> list[dict]:
    with cursor() as cur:
        cur.execute(sql, params)
        return list(cur.fetchall())


def fetch_one(sql: str, params: Any = None) -> dict | None:
    with cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()
