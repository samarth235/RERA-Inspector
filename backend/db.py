"""PostgreSQL access layer (psycopg2 connection pool)."""
from __future__ import annotations

import os
from contextlib import contextmanager
from typing import Any, Iterator

import psycopg2
import psycopg2.extras
from psycopg2.pool import ThreadedConnectionPool

DSN = os.getenv("DATABASE_URL", "postgresql://rera:rera@localhost:5432/rera_inspector")

_pool: ThreadedConnectionPool | None = None


def pool() -> ThreadedConnectionPool:
    global _pool
    if _pool is None:
        _pool = ThreadedConnectionPool(1, 10, DSN, options="-c search_path=rera,public")
    return _pool


@contextmanager
def cursor() -> Iterator[psycopg2.extras.RealDictCursor]:
    """Yield a dict cursor inside one transaction: commit on success, rollback on error."""
    conn = pool().getconn()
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
        pool().putconn(conn, close=broken or conn.closed != 0)


def fetch_all(sql: str, params: Any = None) -> list[dict]:
    with cursor() as cur:
        cur.execute(sql, params)
        return list(cur.fetchall())


def fetch_one(sql: str, params: Any = None) -> dict | None:
    with cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()
