"""Saves confirmed appointment requests exactly once (R8).

Key: request:v1:{call_id}:{seq}, made when the caller confirms and reused on every retry.
Claim by INSERT ... ON CONFLICT DO NOTHING under a unique constraint; if the key was taken, load the saved row:
same details -> return it (not an error); different details -> IdempotencyConflict.
Postgres down: the request is appended to a local spool file (one JSON line, with its key) and `replay()` sends it
once Postgres is back. The key makes a replay of an already saved request a no-op, so nothing is duplicated.
"""

import asyncio
import hashlib
import json
import logging
import os
from dataclasses import dataclass
from datetime import date

from sqlalchemy.exc import DBAPIError, OperationalError
from sqlalchemy.ext.asyncio import AsyncEngine

from app.agent.state import Details
from app.core.exceptions import IdempotencyConflict, StorageUnavailable
from app.repositories.requests import RequestRepository, RequestRow

log = logging.getLogger(__name__)


def request_key(call_id: str, seq: int) -> str:
    return f"request:v1:{call_id}:{seq}"


def details_hash(d: Details) -> str:
    canonical = json.dumps(d.as_strings(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass(frozen=True)
class SaveResult:
    request_id: int
    request_key: str
    created: bool  # False when this was a repeat of an already saved request
    spooled: bool = False  # Postgres was down: kept in the spool file until replay() sends it


class RequestService:
    def __init__(self, engine: AsyncEngine, repo: RequestRepository | None = None, spool_path: str = "") -> None:
        self.engine = engine
        self.repo = repo or RequestRepository()
        self.spool_path = spool_path
        self._spool_lock = asyncio.Lock()

    async def save(self, call_id: str, seq: int, details: Details) -> SaveResult:
        assert details.full_name and details.date_of_birth and details.phone and details.reason
        key = request_key(call_id, seq)
        try:
            return await self._insert(key, call_id, details)
        except StorageUnavailable:
            if not self.spool_path:
                raise
        await self._spool(key, call_id, details)
        log.warning("postgres down: request spooled", extra={"call_id": call_id})
        return SaveResult(0, key, created=True, spooled=True)

    async def replay(self) -> int:
        """Send spooled requests to Postgres. Returns how many were sent; the rest stay for next time."""
        async with self._spool_lock:
            if not self.spool_path:
                return 0
            pending = await asyncio.to_thread(_read_spool, self.spool_path)
            if not pending:
                return 0
            left, sent = [], 0
            for item in pending:
                d = Details(item["full_name"], date.fromisoformat(item["date_of_birth"]), item["phone"], item["reason"])
                try:
                    await self._insert(item["key"], item["call_id"], d)
                    sent += 1
                except StorageUnavailable:
                    left.append(item)
                except IdempotencyConflict:
                    log.error("spooled request conflicts with a saved one: dropped", extra={"call_id": item["call_id"]})
            await asyncio.to_thread(_rewrite_spool, self.spool_path, left)
        if sent:
            log.info("spooled requests sent", extra={"sent": sent, "left": len(left)})
        return sent

    async def _spool(self, key: str, call_id: str, details: Details) -> None:
        line = json.dumps({"key": key, "call_id": call_id, **details.as_strings()}) + "\n"
        async with self._spool_lock:
            try:
                await asyncio.to_thread(_append_spool, self.spool_path, line)
            except OSError as exc:
                raise StorageUnavailable() from exc

    async def _insert(self, key: str, call_id: str, details: Details) -> SaveResult:
        digest = details_hash(details)
        try:
            async with self.engine.begin() as conn:
                new_id = await self.repo.insert_if_new(
                    conn,
                    request_key=key,
                    details_hash=digest,
                    call_id=call_id,
                    full_name=details.full_name,
                    date_of_birth=details.date_of_birth,
                    phone=details.phone,
                    reason=details.reason,
                )
                existing = None if new_id is not None else await self.repo.get_by_key(conn, key)
        except (OperationalError, DBAPIError, OSError) as exc:
            raise StorageUnavailable() from exc
        if new_id is not None:
            return SaveResult(new_id, key, created=True)
        assert existing is not None
        if existing.details_hash != digest:
            raise IdempotencyConflict()
        return SaveResult(existing.id, key, created=False)

    async def recent(self, limit: int = 20, offset: int = 0) -> list[RequestRow]:
        try:
            async with self.engine.connect() as conn:
                return await self.repo.list_recent(conn, limit, offset)
        except (OperationalError, DBAPIError, OSError) as exc:
            raise StorageUnavailable() from exc


def _read_spool(path: str) -> list[dict]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _rewrite_spool(path: str, items: list[dict]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(i) + "\n" for i in items)
    os.replace(tmp, path)  # atomic: a crash leaves the old file or the new one, never half of one


def _append_spool(path: str, line: str) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(line)
        f.flush()
        os.fsync(f.fileno())  # on disk before the caller is told it was sent
