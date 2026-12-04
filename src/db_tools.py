"""
db_tools.py — the ONLY way agents read private farmer data: SecureRepository.

Every private read goes through _authorize(farmer_id, table), which applies the role policy
from src/rbac.py before any SQL runs. Denials raise PermissionError (the agent turns that into
a polite refusal) and every decision, allowed or denied, is written to the audit log.

SQL safety: values are always bound parameters (:farmer_id). Table names cannot be bound, so
they are checked against a fixed whitelist (PRIVATE_TABLES / PUBLIC_TABLES) before use.
Unknown farmer IDs are denied with the same message as forbidden ones, so a user cannot probe
which farmer IDs exist.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import MetaData, text
from sqlalchemy.engine import Engine

from src.data_hygiene import get_now
from src.db import PRIVATE_TABLES, RECONCILIATION_VIEW, app_tables
from src.rbac import EXPERT_DOMAIN_TABLES, AuthContext

audit_log = logging.getLogger("kisanvaani.audit")

# Reference data any logged-in user may read (README: reference, market, operations tables).
PUBLIC_TABLES = {"chemicals", "dose_limits", "msp_procurement", "glossary", "schemes", "depots",
                 "mandi_prices", "depot_inventory", "cold_storage", "knowledge_documents"}

# Columns used to order results deterministically.
_ORDER_BY = {"farmers": "farmer_id", "loans": "loan_id", "ledger": "date, txn_id",
             "orders": "order_id", "storage_bookings": "booking_id",
             "insurance_claims": "claim_id", "subsidy_applications": "application_id"}


class SecureRepository:
    def __init__(self, engine: Engine, auth: AuthContext):
        self.engine = engine
        self.auth = auth

    # ---- policy ------------------------------------------------------------------
    def _deny(self, farmer_id: str, table: str, why: str):
        audit_log.warning("DENY user=%s role=%s farmer=%s table=%s reason=%s",
                          self.auth.user_id, self.auth.role, farmer_id, table, why)
        raise PermissionError(f"Not allowed to view {table} for farmer {farmer_id}")

    def _farmer_district(self, farmer_id: str) -> str | None:
        with self.engine.connect() as conn:
            return conn.execute(text("SELECT district FROM farmers WHERE farmer_id = :fid"),
                                {"fid": farmer_id}).scalar()

    def _open_ticket_domains(self, farmer_id: str) -> set[str]:
        """Domains of open escalation tickets for this farmer assigned to this expert."""
        with self.engine.connect() as conn:
            rows = conn.execute(text(
                "SELECT domain FROM escalation_tickets WHERE farmer_id = :fid "
                "AND status = 'open' AND assigned_to = :uid"),
                {"fid": farmer_id, "uid": self.auth.user_id}).scalars().all()
        return set(rows)

    def _authorize(self, farmer_id: str, table: str) -> None:
        if table not in PRIVATE_TABLES:
            raise ValueError(f"{table} is not a private table")
        auth = self.auth
        if auth.role == "farmer":
            if farmer_id != auth.user_id:
                self._deny(farmer_id, table, "farmer may only read own records")
        elif auth.role == "field_officer":
            district = self._farmer_district(farmer_id)
            if district is None or district != auth.district:
                self._deny(farmer_id, table, f"farmer not in officer district {auth.district}")
        elif auth.role == "expert":
            domains = self._open_ticket_domains(farmer_id) & auth.domains
            allowed_tables = set().union(*(EXPERT_DOMAIN_TABLES.get(d, set()) for d in domains))
            if table not in allowed_tables:
                self._deny(farmer_id, table, "no open ticket in expert's domains covering this table")
        else:                                            # admin and anything unexpected
            self._deny(farmer_id, table, f"role {auth.role} has no access to farmer records")
        audit_log.info("ALLOW user=%s role=%s farmer=%s table=%s",
                       auth.user_id, auth.role, farmer_id, table)

    def _fetch(self, table: str, farmer_id: str) -> list[dict]:
        self._authorize(farmer_id, table)                 # whitelist + policy before any SQL
        sql = f"SELECT * FROM {table} WHERE farmer_id = :fid ORDER BY {_ORDER_BY[table]}"
        with self.engine.connect() as conn:
            return [dict(r) for r in conn.execute(text(sql), {"fid": farmer_id}).mappings()]

    # ---- private reads -------------------------------------------------------------
    def get_farmer_profile(self, farmer_id: str) -> dict:
        rows = self._fetch("farmers", farmer_id)
        return rows[0] if rows else {}

    def get_loans(self, farmer_id: str) -> list[dict]:
        return self._fetch("loans", farmer_id)

    def get_ledger(self, farmer_id: str) -> list[dict]:
        return self._fetch("ledger", farmer_id)

    def get_orders(self, farmer_id: str) -> list[dict]:
        return self._fetch("orders", farmer_id)

    def get_storage_bookings(self, farmer_id: str) -> list[dict]:
        return self._fetch("storage_bookings", farmer_id)

    def get_insurance_claims(self, farmer_id: str) -> list[dict]:
        return self._fetch("insurance_claims", farmer_id)

    def get_subsidy_applications(self, farmer_id: str) -> list[dict]:
        return self._fetch("subsidy_applications", farmer_id)

    def get_order_reconciliation(self, farmer_id: str) -> list[dict]:
        """Member-credit orders and their ledger debit (strict reference match only).
        Needs both order and ledger access."""
        self._authorize(farmer_id, "orders")
        self._authorize(farmer_id, "ledger")
        sql = f"SELECT * FROM {RECONCILIATION_VIEW} WHERE farmer_id = :fid ORDER BY order_id"
        with self.engine.connect() as conn:
            return [dict(r) for r in conn.execute(text(sql), {"fid": farmer_id}).mappings()]

    def list_farmers_in_my_district(self) -> list[dict]:
        """Field officers only: the farmers they serve."""
        if self.auth.role != "field_officer":
            self._deny("*", "farmers", "only field officers can list farmers")
        with self.engine.connect() as conn:
            rows = conn.execute(text("SELECT * FROM farmers WHERE district = :d ORDER BY farmer_id"),
                                {"d": self.auth.district}).mappings().all()
        audit_log.info("ALLOW user=%s role=field_officer list farmers district=%s n=%d",
                       self.auth.user_id, self.auth.district, len(rows))
        return [dict(r) for r in rows]

    # ---- public reference data ----------------------------------------------------------
    def get_reference(self, table: str) -> list[dict]:
        if table not in PUBLIC_TABLES:
            raise PermissionError(f"{table} is not a public reference table")
        with self.engine.connect() as conn:
            return [dict(r) for r in conn.execute(text(f"SELECT * FROM {table}")).mappings()]

    # ---- escalation tickets ----------------------------------------------------------------
    def create_escalation_ticket(self, farmer_id: str, domain: str, reason: str,
                                 assigned_to: str) -> str:
        """Open a ticket for an expert. A farmer may open one only for themselves; staff for
        farmers they may see. Returns the ticket_id."""
        if self.auth.role == "farmer" and farmer_id != self.auth.user_id:
            self._deny(farmer_id, "escalation_tickets", "farmer may only escalate own case")
        if self.auth.role == "field_officer" and self._farmer_district(farmer_id) != self.auth.district:
            self._deny(farmer_id, "escalation_tickets", "farmer not in officer district")
        if self.auth.role in ("admin", "expert"):
            self._deny(farmer_id, "escalation_tickets", f"role {self.auth.role} cannot open tickets")
        ticket_id = f"TK-{uuid.uuid4().hex[:10]}"          # random on purpose: must be unique
        tickets = app_tables(MetaData())["escalation_tickets"]  # typed insert works on both DBs
        with self.engine.begin() as conn:
            conn.execute(tickets.insert().values(
                ticket_id=ticket_id, farmer_id=farmer_id, domain=domain, status="open",
                assigned_to=assigned_to, reason=reason, created_at=get_now()))
        audit_log.info("TICKET %s farmer=%s domain=%s assigned_to=%s by=%s",
                       ticket_id, farmer_id, domain, assigned_to, self.auth.user_id)
        return ticket_id
