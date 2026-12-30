"""Apply backend/migrations/*.sql in name order, once each. Records applied files in schema_migrations.

Usage:  python -m scripts.migrate     (reads DATABASE_URL like the app)
Each file runs in one transaction with its schema_migrations row: Postgres DDL is transactional,
so a failed file leaves nothing behind. One statement per file.
"""

import asyncio
from pathlib import Path

from sqlalchemy import text

from app.core.config import get_settings
from app.core.db import make_engine

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"


def _load(directory: Path) -> list[tuple[str, str]]:
    return [(p.name, p.read_text(encoding="utf-8")) for p in sorted(directory.glob("*.sql"))]


async def migrate(url: str, directory: Path = MIGRATIONS) -> list[str]:
    files = _load(directory)
    engine = make_engine(url)
    applied_now: list[str] = []
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS schema_migrations ("
                    " name VARCHAR(200) PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
                )
            )
            done = set((await conn.execute(text("SELECT name FROM schema_migrations"))).scalars())
        for name, sql in files:
            if name in done:
                continue
            async with engine.begin() as conn:
                await conn.execute(text(sql))
                await conn.execute(text("INSERT INTO schema_migrations (name) VALUES (:n)"), {"n": name})
            applied_now.append(name)
    finally:
        await engine.dispose()
    return applied_now


def main() -> None:
    applied = asyncio.run(migrate(get_settings().database_url))
    print("applied: " + (", ".join(applied) if applied else "nothing new"))


if __name__ == "__main__":
    main()
