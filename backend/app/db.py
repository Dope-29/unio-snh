"""Local PostgreSQL pool lifecycle and readiness."""
from __future__ import annotations

import json
import os

import asyncpg
from pgvector.asyncpg import register_vector


async def init_connection(conn: asyncpg.Connection) -> None:
    await register_vector(conn, schema="extensions")
    await conn.set_type_codec(
        "jsonb", encoder=json.dumps, decoder=json.loads,
        schema="pg_catalog", format="text",
    )


async def create_pool() -> asyncpg.Pool:
    dsn = os.getenv("DATABASE_URL")
    if not dsn:
        raise RuntimeError("DATABASE_URL is required")
    return await asyncpg.create_pool(
        dsn, min_size=2, max_size=5, ssl=False,
        init=init_connection, command_timeout=10,
    )
