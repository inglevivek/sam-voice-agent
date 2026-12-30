"""Table definitions for queries. The schema itself is owned by migrations/*.sql."""

from sqlalchemy import BigInteger, Column, Date, DateTime, MetaData, String, Table

metadata = MetaData()

appointment_requests = Table(
    "appointment_requests",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("request_key", String(100), nullable=False, unique=True),
    Column("details_hash", String(64), nullable=False),
    Column("call_id", String(32), nullable=False),
    Column("full_name", String(200), nullable=False),
    Column("date_of_birth", Date, nullable=False),
    Column("phone", String(20), nullable=False),
    Column("reason", String(1000), nullable=False),
    Column("status", String(20), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)

call_events = Table(
    "call_events",
    metadata,
    Column("id", BigInteger, primary_key=True, autoincrement=True),
    Column("call_id", String(32), nullable=False),
    Column("kind", String(20), nullable=False),  # alert | handoff
    Column("detail", String(200), nullable=False),  # red-flag category or handoff reason: never caller words
    Column("created_at", DateTime(timezone=True), nullable=False),
)
