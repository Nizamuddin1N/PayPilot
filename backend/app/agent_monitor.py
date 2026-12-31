"""Per-turn execution limits and buyer-scoped escalation under the checkout lock."""
from collections import Counter
from datetime import timedelta
from hashlib import sha256
import json

from app import ai_control, inventory, security
from app.audit import log_audit
from app.models import AuditLog

MAX_CALLS = 12
MAX_ROUNDS = 8
WINDOW = timedelta(minutes=5)
THRESHOLD = 3
PURCHASE = {"create_order", "checkout_cart"}
EDITS = {"add_to_cart", "remove_from_cart", "update_quantity"}
REASONS = {
    "multiple": "Multiple checkouts in one response",
    "sequence": "Extra actions after checkout",
    "invalid": "Unrecognized tool or invalid arguments",
    "budget": "Tool execution limit reached",
    "repeat": "Repeated identical lookup",
    "duplicate": "Repeated cart edit",
    "policy": "Purchase outside spending rules",
}


class Watch:
    def __init__(self):
        self.reads = Counter()
        self.edits = set()
        self.rounds = self.calls = 0
        self.outcome = "Answered"

    def inspect(self, calls, schemas):
        """Reject a whole batch before its first side effect."""
        self.rounds += 1
        purchases = [i for i, call in enumerate(calls) if call.name in PURCHASE]
        if len(purchases) > 1:
            return "multiple"
        if purchases and purchases[0] != len(calls) - 1:
            return "sequence"
        if self.calls + len(calls) > MAX_CALLS:
            return "budget"
        for call in calls:
            name, args = call.name, dict(call.args or {})
            if name not in schemas:
                return "invalid"
            schema = schemas[name]
            fields = schema.properties if schema else {}
            if args.keys() - fields.keys() or (schema and set(schema.required or []) - args.keys()):
                return "invalid"
            for field, value in args.items():
                kind = fields[field].type
                if kind == "INTEGER" and type(value) is float and value.is_integer():
                    args[field] = value = int(value)
                if (kind == "STRING" and not isinstance(value, str)
                        or kind == "INTEGER" and type(value) is not int
                        or kind == "BOOLEAN" and type(value) is not bool
                        or kind == "ARRAY" and (not isinstance(value, list)
                                                or not all(isinstance(x, str) for x in value))):
                    return "invalid"
            signature = (name, json.dumps(args, sort_keys=True))
            if name in EDITS:
                if signature in self.edits:
                    return "duplicate"
                self.edits.add(signature)
                self.reads.pop(("view_cart", "{}"), None)
            elif name not in PURCHASE:
                self.reads[signature] += 1
                if self.reads[signature] >= 3:
                    return "repeat"


def recent(db, user):
    rows = (db.query(AuditLog).filter(AuditLog.session_id == user,
            AuditLog.event_type.in_(("agent_violation", "ai_enabled", "ai_disabled")),
            AuditLog.created_at >= inventory.now() - WINDOW)
            .order_by(AuditLog.id.desc()).limit(THRESHOLD))
    strikes = set()
    for row in rows:
        if row.event_type != "agent_violation":
            break
        strikes.add(json.loads(row.detail)["request"])
    return strikes


def report_locked(db, user, key, code):
    """Caller holds the buyer lock and commits the stop, revocations and alert together."""
    if not ai_control.state(db, user)["enabled"]:
        return False
    digest = sha256(key.encode()).hexdigest()
    strikes = recent(db, user)
    if digest not in strikes:
        strikes.add(digest)
        log_audit(db, user, "agent_violation", {"request": digest, "code": code}, commit=False)
    if code != "multiple" and len(strikes) < THRESHOLD:
        return False
    revoked = ai_control.transition(db, user, False, hours=1)
    reason = REASONS[code] if code == "multiple" else "Three violations in five minutes. Latest finding — " + REASONS[code]
    security.signal(db, user, "ai", "agent_suspended", "AI paused for one hour. " + reason)
    log_audit(db, user, "agent_suspended", {"reason": reason, "revoked": revoked}, commit=False)
    return True


def review(db, user):
    rows = (db.query(AuditLog).filter(AuditLog.session_id == user,
            AuditLog.event_type.in_(("agent_turn", "agent_suspended")))
            .order_by(AuditLog.id.desc()).limit(20))
    return {"violations": len(recent(db, user)), "threshold": THRESHOLD,
            "minutes": int(WINDOW.total_seconds() / 60),
            "events": [dict(event=r.event_type, at=ai_control.iso(r.created_at),
                            **json.loads(r.detail)) for r in rows]}
