"""Reads and writes staff-facing call events (alerts, handoffs). The service owns the transaction."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncConnection

from app.models.tables import call_events as t

Kind = Literal["alert", "handoff"]


@dataclass(frozen=True)
class CallEventRow:
    id: int
    call_id: str
    kind: str
    detail: str
    created_at: datetime


class CallEventRepository:
    async def insert(self, conn: AsyncConnection, *, call_id: str, kind: Kind, detail: str) -> CallEventRow:
        stmt = insert(t).values(call_id=call_id, kind=kind, detail=detail).returning(*t.c)
        return CallEventRow(**(await conn.execute(stmt)).mappings().one())

    async def page(self, conn: AsyncConnection, kind: Kind, limit: int, offset: int) -> tuple[list[CallEventRow], int]:
        rows = await conn.execute(select(t).where(t.c.kind == kind).order_by(t.c.id.desc()).limit(limit).offset(offset))
        total = (await conn.execute(select(func.count()).select_from(t).where(t.c.kind == kind))).scalar_one()
        return [CallEventRow(**r) for r in rows.mappings()], total
