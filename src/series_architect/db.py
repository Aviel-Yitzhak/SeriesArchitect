"""PostgreSQL access through a shared, lazily created connection pool."""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from typing import Any

from psycopg2.pool import ThreadedConnectionPool

from series_architect.config import get_settings

logger = logging.getLogger(__name__)

_pool: ThreadedConnectionPool | None = None
_pool_lock = threading.Lock()


def _get_pool() -> ThreadedConnectionPool:
    global _pool
    if _pool is None:
        with _pool_lock:
            if _pool is None:
                s = get_settings()
                _pool = ThreadedConnectionPool(
                    s.db_pool_min,
                    s.db_pool_max,
                    host=s.db_host,
                    port=s.db_port,
                    dbname=s.db_name,
                    user=s.db_user,
                    password=s.db_pass.get_secret_value(),
                )
                logger.info("Database pool created (%s:%s/%s)", s.db_host, s.db_port, s.db_name)
    return _pool


@contextmanager
def connection() -> Iterator[Any]:
    """Borrow a connection; commit on success, roll back on error."""
    pool = _get_pool()
    conn = pool.getconn()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        pool.putconn(conn)


def fetch_all(query: str, params: Sequence[Any] | None = None) -> list[tuple]:
    """Run a SELECT and return all rows as tuples."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchall()


def execute(query: str, params: Sequence[Any] | None = None) -> None:
    """Run an INSERT/UPDATE/DELETE."""
    with connection() as conn, conn.cursor() as cur:
        cur.execute(query, params)


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.closeall()
        _pool = None


if __name__ == "__main__":
    print(fetch_all("SELECT 1"))
