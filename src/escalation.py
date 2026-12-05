"""
escalation.py — the human-expert queue (`escalations` table) and who may see / resolve what.

Opening a hand-over writes two rows when a farmer's records are involved:
  escalation_tickets  the RBAC grant (src/db_tools.SecureRepository.create_escalation_ticket):
                      lets the assigned expert read only the tables their domain needs
  escalations         the queue item: question, language, safety rule, what the farmer was told
Resolving closes both, so the expert's access to the farmer's records ends with the ticket.

Visibility (same policy as src/rbac.py):
  farmer         own escalations
  field_officer  escalations of farmers in their district (and their own)
  expert         escalations assigned to them or in one of their domains
  admin          none (no farmer data)
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import MetaData, select, text, update
from sqlalchemy.engine import Engine

from src.data_hygiene import get_now
from src.db import app_tables

audit_log = logging.getLogger("kisanvaani.audit")

_META = MetaData()
_TABLES = app_tables(_META)
ESCALATIONS = _TABLES["escalations"]
TICKETS = _TABLES["escalation_tickets"]


def ensure_tables(engine: Engine) -> None:
    _META.create_all(engine, tables=[TICKETS, ESCALATIONS], checkfirst=True)


def open_escalation(engine: Engine, repo, *, farmer_id: str | None, domain: str, rule: str, reason: str,
                    expert: str | None, question: str, language: str, channel: str,
                    answer_shown: str = "") -> dict:
    """Create the queue row (+ the RBAC ticket when a farmer is involved). Returns its summary."""
    ensure_tables(engine)
    auth = repo.auth
    ticket_id = None
    if farmer_id and auth.role in ("farmer", "field_officer"):
        ticket_id = repo.create_escalation_ticket(farmer_id, domain, reason, expert)
    escalation_id = ticket_id or f"ESC-{uuid.uuid4().hex[:10]}"
    with engine.begin() as conn:
        conn.execute(ESCALATIONS.insert().values(
            escalation_id=escalation_id, ticket_id=ticket_id, asked_by=auth.user_id,
            asked_by_role=auth.role, farmer_id=farmer_id, domain=domain, rule=rule, reason=reason,
            question=question, language=language, channel=channel, answer_shown=answer_shown,
            assigned_to=expert, status="open", created_at=get_now()))
    audit_log.info("ESCALATION %s domain=%s rule=%s farmer=%s assigned_to=%s by=%s",
                   escalation_id, domain, rule, farmer_id, expert, auth.user_id)
    return {"escalation_id": escalation_id, "ticket_id": ticket_id, "assigned_to": expert,
            "domain": domain, "rule": rule, "status": "open"}


def _row(r) -> dict:
    d = dict(r)
    for k in ("created_at", "resolved_at"):
        if d.get(k) is not None:
            d[k] = d[k].isoformat() if hasattr(d[k], "isoformat") else str(d[k])
    return d


def list_escalations(engine: Engine, auth, status: str | None = "open") -> list[dict]:
    ensure_tables(engine)
    q = select(ESCALATIONS).order_by(ESCALATIONS.c.created_at.desc())
    if status:
        q = q.where(ESCALATIONS.c.status == status)
    with engine.connect() as conn:
        rows = [_row(r) for r in conn.execute(q).mappings()]
        if auth.role == "farmer":
            return [r for r in rows if r["farmer_id"] == auth.user_id or r["asked_by"] == auth.user_id]
        if auth.role == "field_officer":
            mine = set(conn.execute(text("SELECT farmer_id FROM farmers WHERE district = :d"),
                                    {"d": auth.district}).scalars())
            return [r for r in rows if r["farmer_id"] in mine or r["asked_by"] == auth.user_id]
        if auth.role == "expert":
            return [r for r in rows if r["assigned_to"] == auth.user_id or r["domain"] in auth.domains]
    raise PermissionError(f"role {auth.role} cannot view the escalation queue")


def resolve_escalation(engine: Engine, auth, escalation_id: str, resolution: str) -> dict:
    """Only an expert assigned to it (or covering its domain) may resolve; closes the RBAC ticket."""
    if auth.role != "expert":
        raise PermissionError("only experts resolve escalations")
    ensure_tables(engine)
    with engine.begin() as conn:
        row = conn.execute(select(ESCALATIONS).where(ESCALATIONS.c.escalation_id == escalation_id)).mappings().first()
        if row is None:
            raise KeyError(escalation_id)
        if row["assigned_to"] != auth.user_id and row["domain"] not in auth.domains:
            raise PermissionError("escalation is not in your domains")
        conn.execute(update(ESCALATIONS).where(ESCALATIONS.c.escalation_id == escalation_id).values(
            status="resolved", resolved_at=get_now(), resolved_by=auth.user_id, resolution=resolution))
        if row["ticket_id"]:
            conn.execute(update(TICKETS).where(TICKETS.c.ticket_id == row["ticket_id"]).values(status="closed"))
    audit_log.info("RESOLVED %s by=%s", escalation_id, auth.user_id)
    return {"escalation_id": escalation_id, "status": "resolved", "resolved_by": auth.user_id}
