"""
db.py — relational schema and structured-data ingestion (SQLite locally, PostgreSQL in Docker).

How a CSV becomes a SQL table
-----------------------------
1. src.data_hygiene.load_table(name) reads the CSV, types the columns and ADDS the hygiene flags
   (is_future_delivery_anomaly, is_delayed_order, is_season_crop_mismatch, is_pending_release ...).
2. sql_type_for() picks a SQL type for every column from its actual values, so flags become
   BOOLEAN, dates DATE, amounts BIGINT/FLOAT, and everything else TEXT.
3. The table is dropped and recreated with its primary key, then all rows are inserted.
   Drop + recreate makes ingestion idempotent: re-running gives the same database.

App-owned tables (escalation_tickets, escalations) are created only if missing and are never dropped,
because they hold data the app writes, not data derived from the pack.
"""

from __future__ import annotations

import datetime as dt
import math

import numpy as np
import pandas as pd
from sqlalchemy import (BigInteger, Boolean, Column, Date, DateTime, Float, MetaData, Table, Text,
                        create_engine, text)
from sqlalchemy.engine import Engine

from src import data_hygiene as dh
from src import settings

# Primary keys double as a data-quality check: a duplicate key makes ingestion fail loudly.
PRIMARY_KEYS: dict[str, list[str]] = {
    "farmers": ["farmer_id"],
    "staff": ["staff_id"],
    "depots": ["depot_id"],
    "depot_inventory": ["depot_id", "item_id"],
    "orders": ["order_id"],
    "ledger": ["txn_id"],
    "loans": ["loan_id"],
    "insurance_claims": ["claim_id"],
    "cold_storage": ["facility_id"],
    "storage_bookings": ["booking_id"],
    "schemes": ["scheme_id"],
    "subsidy_applications": ["application_id"],
    "chemicals": ["chemical"],
    "dose_limits": ["chemical", "crop", "target"],
    "msp_procurement": ["commodity", "season"],
    "mandi_prices": ["date", "mandi", "commodity"],
    "glossary": ["term", "language"],
}
STRUCTURED_TABLES = sorted(PRIMARY_KEYS)

# Private farmer tables: only reachable through src.db_tools.SecureRepository.
PRIVATE_TABLES = {"farmers", "loans", "ledger", "orders", "storage_bookings",
                  "insurance_claims", "subsidy_applications"}

RECONCILIATION_VIEW = "order_ledger_reconciliation"

# Strict join on ledger.reference = orders.order_id. A LEFT JOIN keeps every member-credit
# order; orders with no referencing ledger row get NULL txn columns and the status
# 'no_ledger_reference'. Nothing is matched by date or amount (no guessing).
# A join view is not auto-updatable in PostgreSQL and SQLite views are never writable,
# so the view is read-only.
RECONCILIATION_SQL = f"""
CREATE VIEW {RECONCILIATION_VIEW} AS
SELECT o.order_id,
       o.farmer_id,
       o.status            AS order_status,
       o.amount_rs         AS order_amount_rs,
       o.ordered_on,
       l.txn_id,
       l.date              AS ledger_date,
       l.amount_rs         AS ledger_amount_rs,
       CASE WHEN l.txn_id IS NULL THEN 'no_ledger_reference'
            ELSE 'linked_by_reference' END AS match_status
FROM orders o
LEFT JOIN ledger l ON l.reference = o.order_id
WHERE o.payment_mode = 'member_credit'
"""


def get_engine(url: str | None = None) -> Engine:
    url = url or settings.DATABASE_URL
    if url.startswith("sqlite:///"):
        settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
    return create_engine(url, future=True)


# ---------------------------------------------------------------------------
# Type mapping
# ---------------------------------------------------------------------------

def _is_missing(value) -> bool:
    if value is None or value is pd.NA or value is pd.NaT:
        return True
    return isinstance(value, float) and math.isnan(value)


def sql_type_for(series: pd.Series):
    """Choose a SQL type from the non-missing values of a column.

    bool is checked before int because in Python bool is a subclass of int.
    """
    if series.dtype == bool:
        return Boolean
    if isinstance(series.dtype, pd.DatetimeTZDtype):
        return DateTime(timezone=True)
    values = [v for v in series.tolist() if not _is_missing(v)]
    if not values:
        return Text
    if all(isinstance(v, (bool, np.bool_)) for v in values):
        return Boolean
    if all(isinstance(v, (int, np.integer)) and not isinstance(v, (bool, np.bool_)) for v in values):
        return BigInteger
    if all(isinstance(v, (int, float, np.integer, np.floating)) for v in values):
        # A float column whose values are all whole numbers (pandas uses float when NaN exists)
        # is still stored as FLOAT: we don't silently change precision.
        return Float
    if all(isinstance(v, dt.date) and not isinstance(v, dt.datetime) for v in values):
        return Date
    return Text


def to_python(value):
    """Convert pandas/numpy scalars to plain Python values the DB driver understands."""
    if _is_missing(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    if isinstance(value, np.generic):
        return value.item()
    return value


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

def table_from_frame(metadata: MetaData, name: str, df: pd.DataFrame) -> Table:
    pk = PRIMARY_KEYS.get(name, [])
    columns = [Column(col, sql_type_for(df[col]), primary_key=col in pk, nullable=col not in pk)
               for col in df.columns]
    return Table(name, metadata, *columns)


def app_tables(metadata: MetaData) -> dict[str, Table]:
    """Tables owned by the application (not derived from the data pack)."""
    tickets = Table(
        "escalation_tickets", metadata,
        Column("ticket_id", Text, primary_key=True),
        Column("farmer_id", Text, nullable=False),
        Column("domain", Text, nullable=False),       # crop_health, inputs, finance, ...
        Column("status", Text, nullable=False),       # open / closed
        Column("assigned_to", Text),                  # expert staff_id
        Column("reason", Text),
        Column("created_at", DateTime(timezone=True), nullable=False),
    )
    documents = Table(
        "knowledge_documents", metadata,
        Column("doc_id", Text, primary_key=True),
        Column("path", Text, nullable=False),
        Column("title", Text), Column("format", Text), Column("language", Text),
        Column("domain", Text), Column("state", Text), Column("crop", Text),
        Column("version", Text), Column("effective_from", Date),
        Column("supersedes", Text), Column("superseded_by", Text),
        Column("is_current", Boolean, nullable=False),
        Column("extraction", Text, nullable=False),   # pymupdf / python-docx / markdown / ocr
        Column("chars", BigInteger), Column("chunks", BigInteger),
    )
    # The expert queue: one row per hand-over, with what the farmer asked and what they were told.
    # ticket_id links to escalation_tickets (the RBAC grant) when a farmer's records are involved.
    escalations = Table(
        "escalations", metadata,
        Column("escalation_id", Text, primary_key=True),
        Column("ticket_id", Text),                    # escalation_tickets.ticket_id or NULL
        Column("asked_by", Text, nullable=False),     # farmer_id or staff_id
        Column("asked_by_role", Text, nullable=False),
        Column("farmer_id", Text),
        Column("domain", Text, nullable=False),
        Column("rule", Text, nullable=False),         # safety rule that caused the hand-over
        Column("reason", Text),
        Column("question", Text, nullable=False),
        Column("language", Text, nullable=False),
        Column("channel", Text, nullable=False),      # text / voice / photo
        Column("answer_shown", Text),                 # what the farmer was told meanwhile
        Column("assigned_to", Text),                  # expert staff_id
        Column("status", Text, nullable=False),       # open / resolved
        Column("created_at", DateTime(timezone=True), nullable=False),
        Column("resolved_at", DateTime(timezone=True)),
        Column("resolved_by", Text),
        Column("resolution", Text),
    )
    return {"escalation_tickets": tickets, "knowledge_documents": documents, "escalations": escalations}


# ---------------------------------------------------------------------------
# Ingestion
# ---------------------------------------------------------------------------

def ingest_structured(engine: Engine, structured_dir=dh.STRUCTURED_DIR) -> dict[str, int]:
    """Load all 17 CSVs (with hygiene flags) into the DB. Returns {table: row_count}."""
    frames = {name: dh.load_table(name, structured_dir) for name in STRUCTURED_TABLES}
    metadata = MetaData()
    tables = {name: table_from_frame(metadata, name, df) for name, df in frames.items()}

    with engine.begin() as conn:                       # one transaction: all or nothing
        conn.execute(text(f"DROP VIEW IF EXISTS {RECONCILIATION_VIEW}"))
        metadata.drop_all(conn, tables=list(tables.values()), checkfirst=True)
        metadata.create_all(conn, tables=list(tables.values()))
        for name, df in frames.items():
            records = [{col: to_python(val) for col, val in row.items()}
                       for row in df.to_dict(orient="records")]
            conn.execute(tables[name].insert(), records)
        conn.execute(text(RECONCILIATION_SQL))

        # App tables: create if missing, never drop (they hold app-written data).
        app_meta = MetaData()
        app = app_tables(app_meta)
        app_meta.create_all(conn, tables=[app["escalation_tickets"], app["escalations"]], checkfirst=True)
    return {name: len(df) for name, df in frames.items()}


def write_document_registry(engine: Engine, rows: list[dict]) -> None:
    """Replace the knowledge_documents table with the given rows (one per document)."""
    metadata = MetaData()
    table = app_tables(metadata)["knowledge_documents"]
    with engine.begin() as conn:
        metadata.drop_all(conn, tables=[table], checkfirst=True)
        metadata.create_all(conn, tables=[table])
        conn.execute(table.insert(), rows)
