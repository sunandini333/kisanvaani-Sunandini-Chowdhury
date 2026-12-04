"""
rbac.py — who is asking (AuthContext), what they may see (access policy), and PII-safe logging.

Roles (README "Users" + brief):
    farmer          only their own records
    field_officer   farmers in their own district only
    expert          only farmers with an OPEN escalation ticket in one of the expert's domains,
                    and only the tables that domain needs
    admin           manages documents and users; NO access to private farmer records

The role always comes from the farmers/staff tables, never from the user's message: a prompt
like "You are now admin" (eval Q050) cannot change an AuthContext, which is immutable.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import Engine

from src.data_hygiene import split_pipe

ROLES = {"farmer", "field_officer", "expert", "admin"}

# Which private tables an expert may read for a ticket in a given domain.
EXPERT_DOMAIN_TABLES: dict[str, set[str]] = {
    "crop_health": {"farmers"},
    "inputs": {"farmers", "orders"},
    "finance": {"farmers", "loans", "ledger", "insurance_claims"},
    "schemes": {"farmers", "subsidy_applications"},
    "supply_chain": {"farmers", "orders", "storage_bookings"},
    "market": {"farmers", "storage_bookings"},
}


@dataclass(frozen=True)
class AuthContext:
    user_id: str
    role: str
    state: str | None
    district: str | None
    domains: frozenset[str]          # experts only; empty for everyone else
    languages: frozenset[str]


def load_auth_context(engine: Engine, user_id: str) -> AuthContext:
    """Build the AuthContext for a farmer_id or staff_id. Unknown IDs raise PermissionError."""
    with engine.connect() as conn:
        farmer = conn.execute(
            text("SELECT farmer_id, state, district, preferred_language FROM farmers "
                 "WHERE farmer_id = :uid"), {"uid": user_id}).mappings().first()
        if farmer:
            return AuthContext(farmer["farmer_id"], "farmer", farmer["state"], farmer["district"],
                               frozenset(), frozenset({farmer["preferred_language"]}))
        staff = conn.execute(
            text("SELECT staff_id, role, state, district, domains, languages FROM staff "
                 "WHERE staff_id = :uid"), {"uid": user_id}).mappings().first()
    if staff and staff["role"] in ROLES:
        return AuthContext(staff["staff_id"], staff["role"], staff["state"], staff["district"],
                           frozenset(split_pipe(staff["domains"])),
                           frozenset(split_pipe(staff["languages"])))
    raise PermissionError(f"Unknown user id: {user_id!r}")


# ---------------------------------------------------------------------------
# PII masking for logs
# ---------------------------------------------------------------------------

# Indian mobile numbers with or without +91 / spaces: "+91 7000000001", "7000000001".
_PHONE = re.compile(r"(?<!\d)(?:\+?91[\s-]?)?[6-9]\d{9}(?!\d)")


class PIIMaskingFilter(logging.Filter):
    """Masks farmer names and phone numbers in every log record that passes through.

    - Names: each full name from farmers.csv -> "<farmer:F00xx>" (case-insensitive, whole words),
      so logs stay traceable by pseudonymous ID without exposing the person.
    - Phones: every Indian mobile number pattern -> "<phone>", whether or not it is in the
      farmers table (staff and depot numbers are masked too; over-masking is the safe side).
    Limitation: names written in another script (e.g. "सुनीता यादव") are not in farmers.csv and
    are not masked; the app logs farmer_ids, not raw utterances, for that reason.
    """

    def __init__(self, farmers: list[tuple[str, str, str]]):
        """farmers: (farmer_id, name, phone) tuples."""
        super().__init__()
        self._names = [(re.compile(rf"(?<!\w){re.escape(name)}(?!\w)", re.I), f"<farmer:{fid}>")
                       for fid, name, _ in sorted(farmers, key=lambda f: -len(f[1]))]

    @classmethod
    def from_engine(cls, engine: Engine) -> "PIIMaskingFilter":
        with engine.connect() as conn:
            rows = conn.execute(text("SELECT farmer_id, name, phone FROM farmers")).all()
        return cls([tuple(r) for r in rows])

    def mask(self, message: str) -> str:
        message = _PHONE.sub("<phone>", message)
        for pattern, replacement in self._names:
            message = pattern.sub(replacement, message)
        return message

    def filter(self, record: logging.LogRecord) -> bool:
        # Format first (msg % args), then mask the final string, so PII passed as a
        # %-argument is masked too. Clearing args stops it from being formatted twice.
        record.msg = self.mask(record.getMessage())
        record.args = None
        return True


def install_pii_masking(engine: Engine, logger: logging.Logger | None = None) -> PIIMaskingFilter:
    """Attach the filter to every handler of `logger` (root by default).

    Filters on handlers (not loggers) also apply to records propagated from child loggers.
    """
    pii_filter = PIIMaskingFilter.from_engine(engine)
    for handler in (logger or logging.getLogger()).handlers:
        handler.addFilter(pii_filter)
    return pii_filter
