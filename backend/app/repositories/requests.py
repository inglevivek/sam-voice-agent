"""Reads and writes appointment requests. No business rules, no commits: the service owns the transaction."""

from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from app.models.tables import appointment_requests as t


@dataclass(frozen=True)
class RequestRow:
    id: int
    request_key: str
    details_hash: str
    call_id: str
    full_name: str
    date_of_birth: date
    phone: str
    reason: str
    status: str
    created_at: datetime


class RequestRepository:
    async def insert_if_new(
        self,
        conn: AsyncConnection,
        *,
        request_key: str,
        details_hash: str,
        call_id: str,
        full_name: str,
        date_of_birth: date,
        phone: str,
        reason: str,
    ) -> int | None:
        """Insert unless the key exists. Returns the new id, or None if the key was already taken.

        The unique constraint picks the winner atomically: no check-then-insert race.
        """
        stmt = (
            insert(t)
            .values(
                request_key=request_key,
                details_hash=details_hash,
                call_id=call_id,
                full_name=full_name,
                date_of_birth=date_of_birth,
                phone=phone,
                reason=reason,
                status="new",
            )
            .on_conflict_do_nothing(index_elements=[t.c.request_key])
            .returning(t.c.id)
        )
        return (await conn.execute(stmt)).scalar_one_or_none()

    async def get_by_key(self, conn: AsyncConnection, request_key: str) -> RequestRow | None:
        row = (await conn.execute(select(t).where(t.c.request_key == request_key))).mappings().first()
        return RequestRow(**row) if row else None

    async def list_recent(self, conn: AsyncConnection, limit: int, offset: int) -> list[RequestRow]:
        rows = await conn.execute(select(t).order_by(t.c.id.desc()).limit(limit).offset(offset))
        return [RequestRow(**r) for r in rows.mappings()]

    async def count(self, conn: AsyncConnection) -> int:
        return (await conn.execute(select(func.count()).select_from(t))).scalar_one()
