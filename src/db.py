"""One shared pool of Postgres connections for code that runs per request.

Opening a connection is slow: Postgres starts a new process and checks the password
each time. Load tests showed the API opening 2-4 new connections per request, which
used most of the server's CPU and hit Postgres's limit of 100 connections at 500 users.
A pool opens a few connections once and lends them out: `with connection() as conn:`
borrows one and gives it back at the end of the block.

The ingest scripts still use src.ingest.common.connect(), since they run once.
"""
import threading

from psycopg_pool import ConnectionPool

from src.ingest.common import read_env

_pool = None
_pool_lock = threading.Lock()


def get_pool():
    """Create the pool on first use, so importing this module never touches the database."""
    global _pool
    with _pool_lock:
        if _pool is None:
            env = read_env()
            _pool = ConnectionPool(
                kwargs={
                    "host": env.get("POSTGRES_HOST", "localhost"),
                    "port": int(env.get("POSTGRES_PORT", 5433)),
                    "dbname": env["POSTGRES_DB"],
                    "user": env["POSTGRES_USER"],
                    "password": env["POSTGRES_PASSWORD"],
                },
                min_size=2,
                # Well under Postgres's max_connections (100). A request waits for a free
                # connection rather than opening its own; queries here take milliseconds.
                max_size=int(env.get("DB_POOL_SIZE", 20)),
                open=True,
            )
        return _pool


def connection():
    """Borrow a connection: `with connection() as conn: conn.execute(...)`."""
    return get_pool().connection()
