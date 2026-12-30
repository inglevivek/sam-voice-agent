"""Saving requests against a real Postgres (the Compose one on port 5433). Skipped when it is not running."""

import asyncio
import os
import uuid
from datetime import date

import pytest
from sqlalchemy import func, select, text

from app.agent.state import Details
from app.core.db import make_engine, ping
from app.core.exceptions import IdempotencyConflict, StorageUnavailable
from app.models.tables import appointment_requests
from app.services.requests import RequestService
from scripts.migrate import migrate

# A separate database in the Compose Postgres, so test rows never show on the staff screen.
DB_URL = os.environ.get("TEST_DATABASE_URL", "postgresql+asyncpg://gp:gp@127.0.0.1:5433/gp_test")


async def _reachable() -> bool:
    admin = make_engine(DB_URL.rsplit("/", 1)[0] + "/gp", isolation_level="AUTOCOMMIT")
    try:
        await asyncio.wait_for(ping(admin), 3)
        async with admin.connect() as conn:
            name = DB_URL.rsplit("/", 1)[1]
            exists = (await conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name})).first()
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{name}"'))
        return True
    except Exception:
        return False
    finally:
        await admin.dispose()


@pytest.fixture
async def service():
    if not await _reachable():
        pytest.skip("Postgres not running on 5433 (docker compose up -d postgres)")
    await migrate(DB_URL)
    engine = make_engine(DB_URL)
    yield RequestService(engine)
    await engine.dispose()


def _details(phone: str = "07700900123") -> Details:
    return Details(full_name="Jane Smith", date_of_birth=date(1980, 2, 1), phone=phone, reason="a cough")


async def _rows_for(service: RequestService, call_id: str) -> int:
    async with service.engine.connect() as conn:
        q = select(func.count()).where(appointment_requests.c.call_id == call_id)
        return (await conn.execute(q)).scalar_one()


async def test_save_then_replay_returns_same_record(service):
    call_id = uuid.uuid4().hex
    first = await service.save(call_id, 1, _details())
    again = await service.save(call_id, 1, _details())
    assert first.created is True
    assert again.created is False
    assert again.request_id == first.request_id
    assert await _rows_for(service, call_id) == 1


async def test_same_key_different_details_fails_loudly(service):
    call_id = uuid.uuid4().hex
    await service.save(call_id, 1, _details())
    with pytest.raises(IdempotencyConflict):
        await service.save(call_id, 1, _details(phone="07700900456"))
    assert await _rows_for(service, call_id) == 1


async def test_concurrent_saves_of_one_request_make_one_row(service):
    call_id = uuid.uuid4().hex
    results = await asyncio.gather(*(service.save(call_id, 1, _details()) for _ in range(8)))
    assert sum(r.created for r in results) == 1
    assert len({r.request_id for r in results}) == 1
    assert await _rows_for(service, call_id) == 1


async def test_second_request_in_same_call_is_a_new_row(service):
    call_id = uuid.uuid4().hex
    await service.save(call_id, 1, _details())
    second = await service.save(call_id, 2, _details())
    assert second.created is True
    assert await _rows_for(service, call_id) == 2


async def test_saved_row_matches_confirmed_details(service):
    call_id = uuid.uuid4().hex
    saved = await service.save(call_id, 1, _details())
    row = next(r for r in await service.recent(limit=50) if r.id == saved.request_id)
    assert (row.full_name, row.date_of_birth, row.phone, row.reason) == (
        "Jane Smith",
        date(1980, 2, 1),
        "07700900123",
        "a cough",
    )


async def test_migrate_is_repeatable(service):
    assert await migrate(DB_URL) == []


async def test_database_down_raises_storage_unavailable():
    engine = make_engine("postgresql+asyncpg://gp:gp@127.0.0.1:1/gp")
    try:
        with pytest.raises(StorageUnavailable):
            await RequestService(engine).save(uuid.uuid4().hex, 1, _details())
    finally:
        await engine.dispose()


async def test_postgres_down_spools_then_replays_once(service, tmp_path):
    spool = str(tmp_path / "spool.jsonl")
    down = RequestService(make_engine("postgresql+asyncpg://gp:gp@127.0.0.1:1/gp"), spool_path=spool)
    call_id = uuid.uuid4().hex
    d = Details("Spool Test", date(1980, 2, 1), "07700900123", "cough")
    result = await down.save(call_id, 1, d)
    assert result.spooled
    await down.save(call_id, 1, d)  # a retry spools the same key again

    up = RequestService(service.engine, spool_path=spool)
    assert await up.replay() == 2
    assert await up.replay() == 0  # the spool is empty now
    async with service.engine.connect() as conn:
        n = (
            await conn.execute(
                select(func.count()).select_from(appointment_requests).where(appointment_requests.c.call_id == call_id)
            )
        ).scalar_one()
    assert n == 1  # the key made the second copy a no-op
    await down.engine.dispose()
