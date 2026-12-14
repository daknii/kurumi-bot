from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

import asyncpg

from kurumi.core.errors import KurumiError

logger = logging.getLogger("kurumi.db.pg_engine")

DEFAULT_PG_MAX_INACTIVE_LIFETIME = 240.0
DEFAULT_PG_STATEMENT_CACHE_SIZE = 0

_INSERT_OR_IGNORE_RE = re.compile(r"(?is)^\s*INSERT\s+OR\s+IGNORE\s+INTO\s+")
_STRFTIME_NOW_RE = re.compile(r"strftime\s*\(\s*'%Y-%m-%dT%H:%M:%fZ'\s*,\s*'now'\s*\)", re.IGNORECASE)
_PG_UTC_NOW = "to_char(NOW() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"Z\"')"


def _is_transient_conn_error(exc: BaseException) -> bool:
    """Return True for dropped/stale connection errors safe to retry on a fresh pooled connection."""
    if isinstance(
        exc,
        (
            asyncpg.ConnectionDoesNotExistError,
            asyncpg.CannotConnectNowError,
            ConnectionResetError,
            BrokenPipeError,
        ),
    ):
        return True
    return isinstance(exc, asyncpg.InterfaceError) and "closed" in str(exc).lower()


def translate_sql_to_postgres(sql: str) -> str:
    """Translate SQLite-flavored repository SQL into PostgreSQL ($1..$N) SQL."""
    out = _STRFTIME_NOW_RE.sub(_PG_UTC_NOW, sql)

    if _INSERT_OR_IGNORE_RE.match(out):
        out = _INSERT_OR_IGNORE_RE.sub("INSERT INTO ", out, count=1).rstrip().rstrip(";")
        if "ON CONFLICT" not in out.upper():
            out = f"{out} ON CONFLICT DO NOTHING"

    # Replace '?' placeholders outside quoted literals with $1, $2, ...
    result: list[str] = []
    in_single = False
    in_double = False
    param_idx = 0
    for ch in out:
        if ch == "'" and not in_double:
            in_single = not in_single
            result.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            result.append(ch)
        elif ch == "?" and not in_single and not in_double:
            param_idx += 1
            result.append(f"${param_idx}")
        else:
            result.append(ch)
    return "".join(result)


def _parse_rowcount(status: str) -> int:
    parts = status.strip().split()
    if parts and parts[-1].isdigit():
        return int(parts[-1])
    return 0


class _PgCursor:
    """aiosqlite.Cursor-compatible wrapper over asyncpg results."""

    def __init__(self, rows: list[Any], rowcount: int) -> None:
        self._rows = rows
        self._pos = 0
        self.rowcount = rowcount

    async def fetchone(self) -> Any | None:
        if self._pos >= len(self._rows):
            return None
        row = self._rows[self._pos]
        self._pos += 1
        return row

    async def fetchall(self) -> list[Any]:
        remaining = self._rows[self._pos :]
        self._pos = len(self._rows)
        return remaining


class _PgExecuteHandle:
    """Supports both `await conn.execute(...)` and `async with conn.execute(...) as cur:`."""

    def __init__(self, adapter: PgConnectionAdapter, sql: str, params: Sequence[Any]) -> None:
        self._adapter = adapter
        self._sql = sql
        self._params = params
        self._cursor: _PgCursor | None = None

    def __await__(self) -> Any:
        return self._run().__await__()

    async def _run(self) -> _PgCursor:
        if self._cursor is None:
            self._cursor = await self._adapter._execute_now(self._sql, self._params)
        return self._cursor

    async def __aenter__(self) -> _PgCursor:
        return await self._run()

    async def __aexit__(self, *_exc: object) -> None:
        return None


class PgConnectionAdapter:
    """Provides an aiosqlite-compatible `.execute()` interface backed by asyncpg."""

    def __init__(
        self,
        *,
        pool: asyncpg.Pool | None = None,
        conn: Any | None = None,
    ) -> None:
        self._pool = pool
        self._conn = conn

    def execute(self, sql: str, params: Sequence[Any] = ()) -> _PgExecuteHandle:
        return _PgExecuteHandle(self, sql, params)

    async def _execute_now(self, sql: str, params: Sequence[Any]) -> _PgCursor:
        pg_sql = translate_sql_to_postgres(sql)
        stripped = pg_sql.lstrip().upper()
        is_query = stripped.startswith("SELECT") or " RETURNING " in stripped

        if self._conn is not None:
            return await self._run_on_conn(self._conn, pg_sql, params, is_query)

        assert self._pool is not None
        for attempt in range(2):
            try:
                async with self._pool.acquire() as acquired:
                    return await self._run_on_conn(acquired, pg_sql, params, is_query)
            except Exception as exc:
                if attempt == 0 and _is_transient_conn_error(exc):
                    logger.warning(
                        "Transient PostgreSQL connection error on query; retrying once: %s",
                        exc,
                    )
                    continue
                raise
        raise AssertionError("unreachable")

    @staticmethod
    async def _run_on_conn(
        conn: Any,
        pg_sql: str,
        params: Sequence[Any],
        is_query: bool,
    ) -> _PgCursor:
        if is_query:
            rows = list(await conn.fetch(pg_sql, *params))
            return _PgCursor(rows=rows, rowcount=len(rows))
        status = await conn.execute(pg_sql, *params)
        return _PgCursor(rows=[], rowcount=_parse_rowcount(status))


class PostgresDatabase:
    """Async PostgreSQL connection pool implementing DatabaseProtocol."""

    dialect = "postgres"

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self.db_path = Path("postgresql")
        self._pool: asyncpg.Pool | None = None

    @property
    def conn(self) -> PgConnectionAdapter:
        if self._pool is None:
            raise RuntimeError("PostgreSQL pool is not initialized. Call connect() first.")
        return PgConnectionAdapter(pool=self._pool)

    async def connect(self) -> None:
        if self._pool is not None:
            return
        self._pool = await asyncpg.create_pool(
            dsn=self.database_url,
            min_size=0,
            max_size=8,
            command_timeout=15.0,
            max_inactive_connection_lifetime=DEFAULT_PG_MAX_INACTIVE_LIFETIME,
            statement_cache_size=DEFAULT_PG_STATEMENT_CACHE_SIZE,
        )

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[PgConnectionAdapter]:
        if self._pool is None:
            raise RuntimeError("PostgreSQL pool is not initialized. Call connect() first.")
        stack = AsyncExitStack()
        raw_conn: Any = None
        for attempt in range(2):
            try:
                raw_conn = await stack.enter_async_context(self._pool.acquire())
                await stack.enter_async_context(raw_conn.transaction())
                break
            except Exception as exc:
                await stack.aclose()
                stack = AsyncExitStack()
                if attempt == 0 and _is_transient_conn_error(exc):
                    logger.warning(
                        "Transient PostgreSQL error starting transaction; retrying once: %s",
                        exc,
                    )
                    continue
                raise

        try:
            yield PgConnectionAdapter(conn=raw_conn)
        except BaseException as exc:
            if not await stack.__aexit__(type(exc), exc, exc.__traceback__):
                raise
        else:
            await stack.__aexit__(None, None, None)

    async def create_verified_backup(
        self,
        dest_path: str | Path,
        *,
        verify_exact_counts: bool = False,
    ) -> Path:
        raise KurumiError(
            "o comando de backup sqlite não está disponível em modo postgresql (use o backup nativo do provedor)."
        )
