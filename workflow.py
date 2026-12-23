"""
workflow.py — ERP Approval & Workflow Engine
============================================

CONCEPTS
--------
WorkflowRule
    Defines WHEN an approval is required and WHO must approve it.
    Each rule has:
      • document_type  – "purchase_order" | "goods_issue" | "goods_receipt"
      • condition_field – field to evaluate (e.g. "gross_total")
      • condition_op   – ">", ">=", "<", "<=", "==" , "always"
      • condition_value – the threshold
      • levels          – ordered list of approval levels:
            [
              {"level": 1, "approver_role": "procurement",  "approver_username": None,  "label": "Line Manager"},
              {"level": 2, "approver_role": None,            "approver_username": "cfo", "label": "CFO"},
            ]
        Each level can target a ROLE (any user with that role) or a specific USERNAME.

ApprovalRequest
    Created whenever a document matches a rule.
    Tracks the current_level, per-level decisions, final status.
    Statuses: PENDING → APPROVED | REJECTED | CANCELLED

Audit Log
    Every state change is written to audit_log_col.
"""

from datetime import datetime
from db import (
    workflow_rules_col, approval_requests_col,
    audit_log_col, users_col, purchase_orders_col,
    get_next_approval_id
)

# ── Rule evaluation ────────────────────────────────────────────────────────────

def evaluate_condition(doc: dict, rule: dict) -> bool:
    """Return True if the document satisfies the rule condition."""
    op = rule.get("condition_op", "always")
    if op == "always":
        return True

    field = rule.get("condition_field", "")
    threshold = float(rule.get("condition_value", 0))
    try:
        value = float(doc.get(field, 0))
    except (TypeError, ValueError):
        return False

    return {
        ">":  value >  threshold,
        ">=": value >= threshold,
        "<":  value <  threshold,
        "<=": value <= threshold,
        "==": value == threshold,
    }.get(op, False)


def find_matching_rules(document_type: str, doc: dict) -> list:
    """Return all active rules that match this document."""
    rules = list(workflow_rules_col.find({"document_type": document_type, "is_active": True}))
    return [r for r in rules if evaluate_condition(doc, r)]


# ── Request creation ───────────────────────────────────────────────────────────

def create_approval_request(document_type: str, document_id: str, doc: dict,
                             created_by: str, rule: dict) -> dict:
    """Create a new ApprovalRequest for a matched rule."""
    levels = rule.get("levels", [])
    level_states = [
        {
            "level":             lv["level"],
            "label":             lv.get("label", f"Level {lv['level']}"),
            "approver_role":     lv.get("approver_role"),
            "approver_username": lv.get("approver_username"),
            "status":            "PENDING",   # PENDING | APPROVED | REJECTED | SKIPPED
            "decided_by":        None,
            "decided_at":        None,
            "comment":           None,
        }
        for lv in sorted(levels, key=lambda x: x["level"])
    ]

    req = {
        "approval_id":   get_next_approval_id(),
        "rule_id":       str(rule["_id"]),
        "rule_name":     rule.get("name", ""),
        "document_type": document_type,
        "document_id":   document_id,
        "document_snapshot": {
            "gross_total":   doc.get("gross_total"),
            "supplier_id":   doc.get("supplier_id"),
            "created_by":    doc.get("created_by"),
            "description":   doc.get("description", ""),
        },
        "current_level": 1,
        "total_levels":  len(level_states),
        "levels":        level_states,
        "status":        "PENDING",       # overall: PENDING | APPROVED | REJECTED | CANCELLED
        "created_by":    created_by,
        "created_at":    datetime.utcnow(),
        "completed_at":  None,
        "priority":      rule.get("priority", "normal"),  # low | normal | high | urgent
    }
    approval_requests_col.insert_one(req)
    _audit(document_type, document_id, "APPROVAL_REQUESTED",
           f"Approval request {req['approval_id']} created by {created_by} (rule: {rule.get('name')})",
           created_by)
    return req


def trigger_approval_workflow(document_type: str, document_id: str,
                               doc: dict, created_by: str) -> list:
    """
    Main entry point. Called when a document is submitted.
    Returns list of created ApprovalRequest dicts (may be empty if no rules match).
    """
    rules = find_matching_rules(document_type, doc)
    created = []
    for rule in rules:
        # Don't create duplicate pending request for same rule+doc
        existing = approval_requests_col.find_one({
            "document_type": document_type,
            "document_id":   document_id,
            "rule_id":       str(rule["_id"]),
            "status":        "PENDING",
        })
        if not existing:
            req = create_approval_request(document_type, document_id, doc, created_by, rule)
            created.append(req)
    return created


# ── Decision processing ────────────────────────────────────────────────────────

def process_decision(approval_id: str, decision: str,
                     decided_by: str, comment: str = "") -> dict:
    """
    Apply an APPROVE or REJECT decision to the current level.
    Returns {"ok": True/False, "message": ..., "request": updated_req}
    """
    req = approval_requests_col.find_one({"approval_id": approval_id})
    if not req:
        return {"ok": False, "message": "Approval request not found."}
    if req["status"] != "PENDING":
        return {"ok": False, "message": f"Request is already {req['status']}."}

    current_level = req["current_level"]

    # Verify the deciding user can act on this level
    level_cfg = next((lv for lv in req["levels"] if lv["level"] == current_level), None)
    if not level_cfg:
        return {"ok": False, "message": "Level configuration not found."}

    if not _can_decide(decided_by, level_cfg):
        return {"ok": False, "message": "You are not authorised to decide on this approval level."}

    now = datetime.utcnow()

    # Update the level state
    new_levels = []
    for lv in req["levels"]:
        if lv["level"] == current_level:
            lv = {**lv, "status": decision, "decided_by": decided_by,
                  "decided_at": now, "comment": comment}
        new_levels.append(lv)

    if decision == "REJECTED":
        # Immediately reject the whole chain
        approval_requests_col.update_one(
            {"approval_id": approval_id},
            {"$set": {"levels": new_levels, "status": "REJECTED", "completed_at": now}}
        )
        _update_document_approval_status(req["document_type"], req["document_id"], "REJECTED")
        _audit(req["document_type"], req["document_id"], "REJECTED",
               f"Level {current_level} rejected by {decided_by}: {comment}", decided_by)

    elif decision == "APPROVED":
        next_level = current_level + 1
        if next_level > req["total_levels"]:
            # All levels approved → fully approved
            approval_requests_col.update_one(
                {"approval_id": approval_id},
                {"$set": {"levels": new_levels, "status": "APPROVED",
                          "current_level": current_level, "completed_at": now}}
            )
            _update_document_approval_status(req["document_type"], req["document_id"], "APPROVED")
            _audit(req["document_type"], req["document_id"], "APPROVED",
                   f"All {req['total_levels']} approval levels completed. Final approval by {decided_by}.",
                   decided_by)
        else:
            # Advance to next level
            approval_requests_col.update_one(
                {"approval_id": approval_id},
                {"$set": {"levels": new_levels, "current_level": next_level}}
            )
            _audit(req["document_type"], req["document_id"], "LEVEL_APPROVED",
                   f"Level {current_level} approved by {decided_by}. Advancing to level {next_level}.",
                   decided_by)

    req = approval_requests_col.find_one({"approval_id": approval_id}, {"_id": 0})
    return {"ok": True, "message": f"Decision '{decision}' recorded.", "request": req}


def cancel_approval_request(approval_id: str, cancelled_by: str, reason: str = "") -> dict:
    req = approval_requests_col.find_one({"approval_id": approval_id})
    if not req:
        return {"ok": False, "message": "Not found."}
    if req["status"] != "PENDING":
        return {"ok": False, "message": f"Cannot cancel — already {req['status']}."}
    approval_requests_col.update_one(
        {"approval_id": approval_id},
        {"$set": {"status": "CANCELLED", "completed_at": datetime.utcnow(),
                  "cancel_reason": reason}}
    )
    _update_document_approval_status(req["document_type"], req["document_id"], "CANCELLED")
    _audit(req["document_type"], req["document_id"], "CANCELLED",
           f"Cancelled by {cancelled_by}: {reason}", cancelled_by)
    return {"ok": True, "message": "Request cancelled."}


# ── User inbox / visibility ────────────────────────────────────────────────────

def get_pending_for_user(username: str) -> list:
    """Return all PENDING requests where this user can act on the current level."""
    user = users_col.find_one({"username": username})
    if not user:
        return []
    user_role = user.get("role", "")

    all_pending = list(approval_requests_col.find({"status": "PENDING"}, {"_id": 0}))
    result = []
    for req in all_pending:
        level_cfg = next((lv for lv in req["levels"] if lv["level"] == req["current_level"]), None)
        if level_cfg and _can_decide(username, level_cfg, user_role=user_role):
            result.append(req)
    return result


def get_requests_created_by(username: str) -> list:
    return list(approval_requests_col.find({"created_by": username}, {"_id": 0}).sort("created_at", -1))


def get_all_requests(filters: dict = None) -> list:
    query = filters or {}
    return list(approval_requests_col.find(query, {"_id": 0}).sort("created_at", -1))


def get_request(approval_id: str) -> dict | None:
    return approval_requests_col.find_one({"approval_id": approval_id}, {"_id": 0})


def get_requests_for_document(document_type: str, document_id: str) -> list:
    return list(approval_requests_col.find(
        {"document_type": document_type, "document_id": document_id},
        {"_id": 0}
    ).sort("created_at", -1))


# ── Document status helpers ────────────────────────────────────────────────────

def get_document_approval_status(document_type: str, document_id: str) -> str:
    """
    Returns the overall approval status for a document:
    NONE | PENDING | APPROVED | REJECTED | CANCELLED | PARTIAL
    """
    reqs = list(approval_requests_col.find(
        {"document_type": document_type, "document_id": document_id}
    ))
    if not reqs:
        return "NONE"
    statuses = [r["status"] for r in reqs]
    if "PENDING"  in statuses: return "PENDING"
    if "REJECTED" in statuses: return "REJECTED"
    if all(s == "APPROVED"  for s in statuses): return "APPROVED"
    if all(s == "CANCELLED" for s in statuses): return "CANCELLED"
    return "PARTIAL"


def _update_document_approval_status(document_type: str, document_id: str, status: str):
    """Propagate approval outcome back to the source document."""
    if document_type == "purchase_order":
        purchase_orders_col.update_one(
            {"po_id": document_id},
            {"$set": {"approval_status": status, "approval_updated_at": datetime.utcnow()}}
        )


# ── Internal helpers ───────────────────────────────────────────────────────────

def _can_decide(username: str, level_cfg: dict, user_role: str = None) -> bool:
    """Check if username can decide on this level config."""
    specific_user = level_cfg.get("approver_username")
    required_role  = level_cfg.get("approver_role")
    if specific_user:
        return username == specific_user
    if required_role:
        if user_role is None:
            u = users_col.find_one({"username": username})
            user_role = u.get("role", "") if u else ""
        return user_role == required_role
    return False


def _audit(document_type: str, document_id: str, action: str, detail: str, actor: str):
    audit_log_col.insert_one({
        "document_type": document_type,
        "document_id":   document_id,
        "action":        action,
        "detail":        detail,
        "actor":         actor,
        "timestamp":     datetime.utcnow(),
    })


def get_audit_trail(document_type: str, document_id: str) -> list:
    return list(audit_log_col.find(
        {"document_type": document_type, "document_id": document_id},
        {"_id": 0}
    ).sort("timestamp", 1))
