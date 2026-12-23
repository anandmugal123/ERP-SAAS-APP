"""
routes/workflow_routes.py
=========================

EMAIL NOTIFICATIONS — 3 events:
  1. PO submitted for approval
       → Submitter gets "Your PO is under review" email
       → Approvers at Level 1 get "Action required" email

  2. Level N approved (more levels remain)
       → Next-level approvers get "Action required" email

  3. Final decision (all levels approved OR any level rejected)
       → Submitter gets "Approved / Rejected" outcome email
"""

import logging
from flask import Blueprint, render_template, request, redirect, url_for, flash, session, jsonify
from bson import ObjectId
from datetime import datetime

from db import workflow_rules_col, approval_requests_col, users_col, purchase_orders_col
from auth import login_required, permission_required, admin_required
from workflow import (
    get_pending_for_user, get_requests_created_by, get_all_requests,
    get_request, process_decision, cancel_approval_request,
    get_audit_trail, get_requests_for_document
)
from mailer import send_email, is_mail_configured

log = logging.getLogger(__name__)

wf_bp = Blueprint("workflow", __name__, url_prefix="/workflow")

PRIORITY_COLORS = {
    "low": "secondary", "normal": "primary", "high": "warning", "urgent": "danger"
}
STATUS_COLORS = {
    "PENDING": "warning", "APPROVED": "success",
    "REJECTED": "danger",  "CANCELLED": "secondary"
}
DOC_TYPES = ["purchase_order", "goods_issue", "goods_receipt"]
DOC_LABELS = {
    "purchase_order": "Purchase Order",
    "goods_issue":    "Goods Issue",
    "goods_receipt":  "Goods Receipt",
}
CONDITION_OPS = [
    (">",      "Greater than"),
    (">=",     "Greater than or equal"),
    ("<",      "Less than"),
    ("<=",     "Less than or equal"),
    ("==",     "Equal to"),
    ("always", "Always (unconditional)"),
]
CONDITION_FIELDS = {
    "purchase_order": [("gross_total", "Gross Total (₹)"), ("subtotal", "Subtotal (₹)")],
    "goods_issue":    [("total_qty",   "Total Quantity")],
    "goods_receipt":  [("total_qty",   "Total Quantity")],
}


# ═══════════════════════════════════════════════════════════════════
# PUBLIC — called from purchase_order.py right after PO is saved
# ═══════════════════════════════════════════════════════════════════

def notify_on_submission(approval_req: dict):
    """
    Two emails sent when a new approval request is created:
      1. Submitter  → "Your document is under review"
      2. Approvers  → "Action required — please approve"
    """
    _notify_submitter_pending(approval_req)
    _notify_approvers_for_level(approval_req, level=1)


# keep old name working too (called from some paths)
def notify_approvers_new_request(approval_req: dict):
    notify_on_submission(approval_req)


# ═══════════════════════════════════════════════════════════════════
# INBOX
# ═══════════════════════════════════════════════════════════════════

@wf_bp.route("/inbox")
@login_required
@permission_required("workflow.view")
def inbox():
    username     = session.get("username")
    pending      = get_pending_for_user(username)
    my_submitted = get_requests_created_by(username)

    for r in pending + my_submitted:
        r["status_color"]   = STATUS_COLORS.get(r["status"], "secondary")
        r["priority_color"] = PRIORITY_COLORS.get(r.get("priority", "normal"), "primary")
        r["doc_label"]      = DOC_LABELS.get(r["document_type"], r["document_type"])

    return render_template("workflow/inbox.html",
                           pending=pending,
                           my_submitted=my_submitted,
                           status_colors=STATUS_COLORS,
                           priority_colors=PRIORITY_COLORS)


# ═══════════════════════════════════════════════════════════════════
# ALL REQUESTS (admin view)
# ═══════════════════════════════════════════════════════════════════

@wf_bp.route("/all")
@login_required
@permission_required("workflow.admin")
def all_requests():
    status_filter = request.args.get("status", "")
    doc_filter    = request.args.get("doc_type", "")
    query = {}
    if status_filter: query["status"] = status_filter
    if doc_filter:    query["document_type"] = doc_filter

    reqs = get_all_requests(query)
    for r in reqs:
        r["status_color"]   = STATUS_COLORS.get(r["status"], "secondary")
        r["priority_color"] = PRIORITY_COLORS.get(r.get("priority", "normal"), "primary")
        r["doc_label"]      = DOC_LABELS.get(r["document_type"], r["document_type"])

    return render_template("workflow/all_requests.html",
                           reqs=reqs,
                           status_filter=status_filter,
                           doc_filter=doc_filter,
                           doc_types=DOC_LABELS,
                           status_colors=STATUS_COLORS)


# ═══════════════════════════════════════════════════════════════════
# REQUEST DETAIL
# ═══════════════════════════════════════════════════════════════════

@wf_bp.route("/<approval_id>")
@login_required
@permission_required("workflow.view")
def view_request(approval_id):
    req = get_request(approval_id)
    if not req:
        flash("Approval request not found.", "danger")
        return redirect(url_for("workflow.inbox"))

    username  = session.get("username")
    user_role = session.get("role")
    audit_trail = get_audit_trail(req["document_type"], req["document_id"])

    can_decide = False
    if req["status"] == "PENDING":
        cur_lv = next((lv for lv in req["levels"] if lv["level"] == req["current_level"]), None)
        if cur_lv:
            specific = cur_lv.get("approver_username")
            role_req = cur_lv.get("approver_role")
            can_decide = (specific and username == specific) or \
                         (role_req and user_role == role_req)

    source_doc = None
    if req["document_type"] == "purchase_order":
        source_doc = purchase_orders_col.find_one({"po_id": req["document_id"]}, {"_id": 0})

    req["status_color"]   = STATUS_COLORS.get(req["status"], "secondary")
    req["priority_color"] = PRIORITY_COLORS.get(req.get("priority", "normal"), "primary")
    req["doc_label"]      = DOC_LABELS.get(req["document_type"], req["document_type"])

    for lv in req["levels"]:
        lv["status_color"] = {
            "PENDING": "warning", "APPROVED": "success",
            "REJECTED": "danger",  "SKIPPED": "secondary"
        }.get(lv["status"], "secondary")

    for entry in audit_trail:
        entry["action_color"] = {
            "APPROVAL_REQUESTED": "info",
            "LEVEL_APPROVED":     "success",
            "APPROVED":           "success",
            "REJECTED":           "danger",
            "CANCELLED":          "secondary",
        }.get(entry["action"], "secondary")

    return render_template("workflow/view_request.html",
                           req=req, can_decide=can_decide,
                           source_doc=source_doc, audit_trail=audit_trail)


# ═══════════════════════════════════════════════════════════════════
# DECISION
# ═══════════════════════════════════════════════════════════════════

@wf_bp.route("/<approval_id>/decide", methods=["POST"])
@login_required
@permission_required("workflow.approve")
def decide(approval_id):
    decision = request.form.get("decision", "").upper()
    comment  = request.form.get("comment", "").strip()
    username = session.get("username")

    if decision not in ("APPROVED", "REJECTED"):
        flash("Invalid decision.", "danger")
        return redirect(url_for("workflow.view_request", approval_id=approval_id))

    req_before  = get_request(approval_id)
    level_acted = req_before["current_level"] if req_before else 1

    result = process_decision(approval_id, decision, username, comment)

    if result["ok"]:
        req_after = result["request"]
        flash(f"✓ {decision.capitalize()} successfully.",
              "success" if decision == "APPROVED" else "danger")

        if decision == "APPROVED":
            next_level = level_acted + 1
            if next_level <= req_after["total_levels"] and req_after["status"] == "PENDING":
                # More levels — email next-level approvers
                _notify_approvers_for_level(req_after, level=next_level)
            else:
                # All done — email submitter final outcome
                _notify_submitter_outcome(req_after, "APPROVED", username, comment)
        else:
            # Rejected — email submitter
            _notify_submitter_outcome(req_after, "REJECTED", username, comment)
    else:
        flash(f"Error: {result['message']}", "danger")

    return redirect(url_for("workflow.view_request", approval_id=approval_id))


@wf_bp.route("/<approval_id>/cancel", methods=["POST"])
@login_required
def cancel(approval_id):
    reason   = request.form.get("reason", "").strip()
    username = session.get("username")
    req      = get_request(approval_id)

    if not req:
        flash("Request not found.", "danger")
        return redirect(url_for("workflow.inbox"))

    if req["created_by"] != username and session.get("role") != "admin":
        flash("Only the submitter or an admin can cancel this request.", "danger")
        return redirect(url_for("workflow.view_request", approval_id=approval_id))

    result = cancel_approval_request(approval_id, username, reason)
    flash(result["message"], "success" if result["ok"] else "danger")
    return redirect(url_for("workflow.inbox"))


# ═══════════════════════════════════════════════════════════════════
# WORKFLOW RULES
# ═══════════════════════════════════════════════════════════════════

@wf_bp.route("/rules")
@login_required
@permission_required("workflow.admin")
def rule_list():
    rules = list(workflow_rules_col.find({}, {
        "_id": 1, "name": 1, "document_type": 1,
        "condition_op": 1, "condition_field": 1, "condition_value": 1,
        "levels": 1, "priority": 1, "is_active": 1
    }))
    for r in rules:
        r["_id"]            = str(r["_id"])
        r["doc_label"]      = DOC_LABELS.get(r.get("document_type", ""), r.get("document_type", ""))
        r["priority_color"] = PRIORITY_COLORS.get(r.get("priority", "normal"), "primary")
    return render_template("workflow/rule_list.html", rules=rules,
                           doc_labels=DOC_LABELS, priority_colors=PRIORITY_COLORS)


@wf_bp.route("/rules/create", methods=["GET", "POST"])
@login_required
@permission_required("workflow.admin")
def create_rule():
    users = list(users_col.find({"is_active": True},
                                {"username": 1, "full_name": 1, "role": 1, "_id": 0}))
    roles = ["admin", "procurement", "warehouse", "viewer"]

    if request.method == "POST":
        form        = request.form
        level_count = int(form.get("level_count", 1))
        levels = []
        for i in range(1, level_count + 1):
            approver_type = form.get(f"level_{i}_type", "role")
            levels.append({
                "level":             i,
                "label":             form.get(f"level_{i}_label", f"Level {i}"),
                "approver_role":     form.get(f"level_{i}_role") if approver_type == "role" else None,
                "approver_username": form.get(f"level_{i}_user") if approver_type == "user" else None,
            })

        rule = {
            "name":            form.get("name", "").strip(),
            "document_type":   form.get("document_type"),
            "condition_op":    form.get("condition_op"),
            "condition_field": form.get("condition_field") if form.get("condition_op") != "always" else "",
            "condition_value": float(form.get("condition_value") or 0),
            "levels":          levels,
            "priority":        form.get("priority", "normal"),
            "notify_email":    form.get("notify_email") == "on",
            "is_active":       True,
            "created_by":      session.get("username"),
            "created_at":      datetime.utcnow(),
        }
        if not rule["name"]:
            flash("Rule name is required.", "danger")
            return render_template("workflow/rule_form.html", rule={}, users=users,
                                   roles=roles, doc_types=DOC_TYPES, doc_labels=DOC_LABELS,
                                   condition_ops=CONDITION_OPS, condition_fields=CONDITION_FIELDS,
                                   priority_colors=PRIORITY_COLORS, edit=False)

        workflow_rules_col.insert_one(rule)
        flash(f"Workflow rule '{rule['name']}' created!", "success")
        return redirect(url_for("workflow.rule_list"))

    return render_template("workflow/rule_form.html", rule={}, users=users,
                           roles=roles, doc_types=DOC_TYPES, doc_labels=DOC_LABELS,
                           condition_ops=CONDITION_OPS, condition_fields=CONDITION_FIELDS,
                           priority_colors=PRIORITY_COLORS, edit=False)


@wf_bp.route("/rules/<rule_id>/edit", methods=["GET", "POST"])
@login_required
@permission_required("workflow.admin")
def edit_rule(rule_id):
    try:
        obj_id = ObjectId(rule_id)
    except Exception:
        flash("Invalid rule ID.", "danger")
        return redirect(url_for("workflow.rule_list"))

    rule = workflow_rules_col.find_one({"_id": obj_id})
    if not rule:
        flash("Rule not found.", "danger")
        return redirect(url_for("workflow.rule_list"))
    rule["_id"] = str(rule["_id"])

    users = list(users_col.find({"is_active": True},
                                {"username": 1, "full_name": 1, "role": 1, "_id": 0}))
    roles = ["admin", "procurement", "warehouse", "viewer"]

    if request.method == "POST":
        form        = request.form
        level_count = int(form.get("level_count", 1))
        levels = []
        for i in range(1, level_count + 1):
            approver_type = form.get(f"level_{i}_type", "role")
            levels.append({
                "level":             i,
                "label":             form.get(f"level_{i}_label", f"Level {i}"),
                "approver_role":     form.get(f"level_{i}_role") if approver_type == "role" else None,
                "approver_username": form.get(f"level_{i}_user") if approver_type == "user" else None,
            })

        update = {
            "name":            form.get("name", "").strip(),
            "document_type":   form.get("document_type"),
            "condition_op":    form.get("condition_op"),
            "condition_field": form.get("condition_field") if form.get("condition_op") != "always" else "",
            "condition_value": float(form.get("condition_value") or 0),
            "levels":          levels,
            "priority":        form.get("priority", "normal"),
            "notify_email":    form.get("notify_email") == "on",
            "is_active":       form.get("is_active") == "on",
            "updated_at":      datetime.utcnow(),
        }
        workflow_rules_col.update_one({"_id": obj_id}, {"$set": update})
        flash("Rule updated successfully!", "success")
        return redirect(url_for("workflow.rule_list"))

    return render_template("workflow/rule_form.html", rule=rule, users=users,
                           roles=roles, doc_types=DOC_TYPES, doc_labels=DOC_LABELS,
                           condition_ops=CONDITION_OPS, condition_fields=CONDITION_FIELDS,
                           priority_colors=PRIORITY_COLORS, edit=True)


@wf_bp.route("/rules/<rule_id>/toggle", methods=["POST"])
@login_required
@permission_required("workflow.admin")
def toggle_rule(rule_id):
    try:
        obj_id = ObjectId(rule_id)
    except Exception:
        flash("Invalid rule ID.", "danger")
        return redirect(url_for("workflow.rule_list"))
    rule = workflow_rules_col.find_one({"_id": obj_id})
    if rule:
        workflow_rules_col.update_one(
            {"_id": obj_id},
            {"$set": {"is_active": not rule.get("is_active", True)}}
        )
        flash("Rule status toggled.", "success")
    return redirect(url_for("workflow.rule_list"))


@wf_bp.route("/rules/<rule_id>/delete", methods=["POST"])
@login_required
@permission_required("workflow.admin")
def delete_rule(rule_id):
    try:
        obj_id = ObjectId(rule_id)
    except Exception:
        flash("Invalid rule ID.", "danger")
        return redirect(url_for("workflow.rule_list"))
    workflow_rules_col.delete_one({"_id": obj_id})
    flash("Rule deleted.", "success")
    return redirect(url_for("workflow.rule_list"))


# ═══════════════════════════════════════════════════════════════════
# API
# ═══════════════════════════════════════════════════════════════════

@wf_bp.route("/api/pending-count")
@login_required
def pending_count():
    count = len(get_pending_for_user(session.get("username")))
    return jsonify({"count": count})


# ═══════════════════════════════════════════════════════════════════
# INTERNAL EMAIL HELPERS
# ═══════════════════════════════════════════════════════════════════

def _safe_send(to_email: str, subject: str, html: str, text: str = "") -> None:
    """Send email and log any failure — never raises an exception."""
    try:
        result = send_email(to_email, subject, html, text)
        if result["ok"]:
            log.info("Email sent to %s: %s", to_email, subject)
        else:
            log.warning("Email FAILED to %s (%s): %s",
                        to_email, subject, result.get("message", "unknown"))
    except Exception as exc:
        log.error("Email exception to %s: %s", to_email, exc)


def _get_user(username: str) -> dict | None:
    return users_col.find_one({"username": username}, {"_id": 0})


def _fmt_amount(req: dict) -> str:
    amt = req.get("document_snapshot", {}).get("gross_total")
    if amt:
        return f"₹{float(amt):,.2f}"
    return ""


def _header(title: str, subtitle: str, icon: str = "📋",
            grad: str = "linear-gradient(135deg,#4f46e5,#06b6d4)") -> str:
    return f"""
    <div style="background:{grad};border-radius:16px 16px 0 0;
                padding:32px 36px;text-align:center;color:white">
      <div style="font-size:44px;margin-bottom:8px">{icon}</div>
      <h1 style="margin:0;font-size:22px;font-weight:800;letter-spacing:-.3px">{title}</h1>
      <p style="margin:6px 0 0;opacity:.85;font-size:14px">{subtitle}</p>
    </div>"""


def _footer() -> str:
    return f"""
    <div style="background:#f9fafb;border:1px solid #e5e7eb;border-top:none;
                border-radius:0 0 16px 16px;padding:16px 36px;
                text-align:center;font-size:11px;color:#9ca3af">
      ERP Suite — Automated Workflow Notification &nbsp;·&nbsp;
      {datetime.utcnow().strftime('%d %b %Y %H:%M')} UTC
    </div>"""


def _detail_box(rows: list[tuple]) -> str:
    """rows = list of (label, value) tuples"""
    cells = "".join(
        f"<div style='display:flex;gap:8px;padding:5px 0;border-bottom:1px solid #f3f4f6'>"
        f"<span style='color:#6b7280;min-width:130px;font-size:13px'>{lbl}</span>"
        f"<span style='font-weight:600;font-size:13px;color:#111'>{val}</span></div>"
        for lbl, val in rows
    )
    return f"""
    <div style="background:#f9fafb;border:1px solid #e5e7eb;border-radius:12px;
                padding:16px 20px;margin:20px 0">{cells}</div>"""


# ── 1. Notify submitter: "your document is under review" ──────────

def _notify_submitter_pending(req: dict) -> None:
    """
    Sent to the person who created the PO when it enters the approval queue.
    Subject: 'Your Purchase Order PO00001 has been submitted for approval'
    """
    if not is_mail_configured():
        log.warning("Mail not configured — skipping submitter-pending notification")
        return

    submitter = _get_user(req.get("created_by", ""))
    if not submitter:
        log.warning("Submitter user not found: %s", req.get("created_by"))
        return
    to_email = submitter.get("email", "")
    if not to_email:
        log.warning("Submitter %s has no email address — skipping notification",
                    req.get("created_by"))
        return

    doc_label   = DOC_LABELS.get(req.get("document_type", ""), "Document")
    doc_id      = req.get("document_id", "")
    full_name   = submitter.get("full_name") or submitter.get("username", "")
    priority    = req.get("priority", "normal").upper()
    amount      = _fmt_amount(req)
    total_lvls  = req.get("total_levels", 1)
    rule_name   = req.get("rule_name", "")
    approval_id = req.get("approval_id", "")

    level_chain = " → ".join(
        lv.get("label", f"Level {lv['level']}")
        for lv in sorted(req.get("levels", []), key=lambda x: x["level"])
    )

    detail_rows = [
        ("Document",     f"{doc_label} — {doc_id}"),
        ("Approval ID",  approval_id),
        ("Rule",         rule_name),
        ("Approval Levels", f"{total_lvls} level{'s' if total_lvls > 1 else ''}"),
        ("Chain",        level_chain),
        ("Priority",     priority),
    ]
    if amount:
        detail_rows.insert(2, ("Amount", amount))

    html = f"""<!DOCTYPE html><html><head><meta charset="UTF-8"></head>
<body style="margin:0;padding:0;background:#f3f4f6;font-family:Inter,Arial,sans-serif">
<div style="max-width:580px;margin:32px auto">
  {_header(f'{doc_label} Under Review',
           f'{doc_id} has been submitted for approval', '⏳',
           'linear-gradient(135deg,#f59e0b,#d97706)')}
  <div style="background:white;padding:32px 36px;border:1px solid #e5e7eb;border-top:none">
    <p style="color:#374151;font-size:15px;margin-top:0">Hi <strong>{full_name}</strong>,</p>
    <p style="color:#374151;font-size:14px;line-height:1.7">
      Your <strong>{doc_label}</strong>
      <code style="background:#fef3c7;color:#92400e;padding:2px 8px;border-radius:4px">{doc_id}</code>
      has been <strong>submitted for approval</strong> and is now under review.
      You will be notified by email once a decision is made.
    </p>
    {_detail_box(detail_rows)}
    <div style="background:#fffbeb;border:1px solid #fde68a;border-radius:10px;
                padding:14px 16px;font-size:13px;color:#92400e">
      ⏰ <strong>Note:</strong> This document cannot be processed until all
      {total_lvls} approval level{'s are' if total_lvls > 1 else ' is'} completed.
      You can track the approval status in the
      <a href="http://localhost:5000/workflow/inbox" style="color:#92400e">Workflow Inbox</a>.
    </div>
  </div>
  {_footer()}
</div></body></html>"""

    text = (
        f"ERP Suite — {doc_label} Submitted for Approval\n\n"
        f"Hi {full_name},\n\n"
        f"Your {doc_label} {doc_id} has been submitted for approval.\n"
        f"Approval ID : {approval_id}\n"
        f"Rule        : {rule_name}\n"
        f"Levels      : {total_lvls}\n"
        f"Chain       : {level_chain}\n"
        f"Priority    : {priority}\n\n"
        f"You will be notified once a decision is made.\n\n"
        f"Track progress: http://localhost:5000/workflow/inbox\n\n"
        f"— ERP Suite"
    )

    _safe_send(
        to_email,
        f"[Under Review] {doc_label} {doc_id} submitted for approval",
        html, text
    )


# ── 2. Notify approvers: "action required" ────────────────────────

def _get_approver_emails_for_level(req: dict, level: int) -> list[dict]:
    """Return list of {email, full_name, username} for users who can approve `level`."""
    level_cfg = next((lv for lv in req.get("levels", []) if lv["level"] == level), None)
    if not level_cfg:
        return []

    specific_user = level_cfg.get("approver_username")
    required_role = level_cfg.get("approver_role")
    recipients    = []

    if specific_user:
        u = users_col.find_one({"username": specific_user, "is_active": True})
        if u and u.get("email"):
            recipients.append({
                "email":     u["email"],
                "full_name": u.get("full_name") or specific_user,
                "username":  specific_user,
            })
        elif u and not u.get("email"):
            log.warning("Approver %s has no email — skipping", specific_user)
    elif required_role:
        for u in users_col.find({"role": required_role, "is_active": True}):
            if u.get("email"):
                recipients.append({
                    "email":     u["email"],
                    "full_name": u.get("full_name") or u["username"],
                    "username":  u["username"],
                })
            else:
                log.warning("Approver %s (role=%s) has no email — skipping",
                            u.get("username"), required_role)

    if not recipients:
        log.warning("No email recipients found for level %d of request %s",
                    level, req.get("approval_id"))
    return recipients


def _notify_approvers_for_level(req: dict, level: int) -> None:
    """Email all users who need to act on `level`."""
    if not is_mail_configured():
        log.warning("Mail not configured — skipping approver notification for level %d", level)
        return

    recipients = _get_approver_emails_for_level(req, level)
    if not recipients:
        return

    doc_label   = DOC_LABELS.get(req.get("document_type", ""), "Document")
    doc_id      = req.get("document_id", "")
    level_cfg   = next((lv for lv in req.get("levels", []) if lv["level"] == level), {})
    level_label = level_cfg.get("label", f"Level {level}")
    total_lvls  = req.get("total_levels", 1)
    priority    = req.get("priority", "normal").upper()
    rule_name   = req.get("rule_name", "")
    approval_id = req.get("approval_id", "")
    amount      = _fmt_amount(req)
    submitter   = req.get("created_by", "")
    created_at  = req.get("created_at")
    created_str = created_at.strftime("%d %b %Y %H:%M") if created_at else "N/A"
    approval_url = f"http://localhost:5000/workflow/{approval_id}"

    for recipient in recipients:
        detail_rows = [
            ("Document",     f"{doc_label} — {doc_id}"),
            ("Approval ID",  approval_id),
            ("Rule",         rule_name),
            ("Submitted by", submitter),
            ("Submitted at", f"{created_str} UTC"),
            ("Your Level",   f"{level_label} ({level} of {total_lvls})"),
            ("Priority",     priority),
        ]
        if amount:
            detail_rows.insert(2, ("Amount", amount))

        full_name = recipient["full_name"]

        html = f"""<!DOCTYPE html><html><head><meta charset="UTF-8"></head>
<body style="margin:0;padding:0;background:#f3f4f6;font-family:Inter,Arial,sans-serif">
<div style="max-width:580px;margin:32px auto">
  {_header('Approval Required',
           f'{doc_label} {doc_id} needs your decision')}
  <div style="background:white;padding:32px 36px;border:1px solid #e5e7eb;border-top:none">
    <p style="color:#374151;font-size:15px;margin-top:0">Hi <strong>{full_name}</strong>,</p>
    <p style="color:#374151;font-size:14px;line-height:1.7">
      A <strong>{doc_label}</strong> has been submitted for approval and
      requires <strong>your decision</strong> at <strong>{level_label}</strong>.
    </p>
    {_detail_box(detail_rows)}
    <div style="text-align:center;margin:28px 0 16px">
      <a href="{approval_url}"
         style="display:inline-block;background:linear-gradient(135deg,#4f46e5,#3730a3);
                color:white;text-decoration:none;padding:15px 40px;border-radius:12px;
                font-weight:700;font-size:15px;
                box-shadow:0 4px 16px rgba(79,70,229,.35)">
        ✅ &nbsp; Review &amp; Decide
      </a>
    </div>
    <p style="text-align:center;color:#9ca3af;font-size:12px;margin:0">
      Or open: <code style="font-size:11px">{approval_url}</code>
    </p>
    <div style="margin-top:20px;background:#fffbeb;border:1px solid #fde68a;
                border-radius:10px;padding:14px 16px;font-size:13px;color:#92400e">
      ⏰ Please review promptly. The document is on hold until all approval
      levels are completed.
    </div>
  </div>
  {_footer()}
</div></body></html>"""

        text = (
            f"[Action Required] {doc_label} {doc_id} — Approval Needed\n\n"
            f"Hi {full_name},\n\n"
            f"A {doc_label} ({doc_id}) needs your approval at {level_label}.\n\n"
            f"Approval ID : {approval_id}\n"
            f"Rule        : {rule_name}\n"
            f"Submitted by: {submitter}\n"
            f"Amount      : {amount}\n"
            f"Priority    : {priority}\n"
            f"Your Level  : {level_label} ({level} of {total_lvls})\n\n"
            f"Open link to approve or reject:\n{approval_url}\n\n"
            f"— ERP Suite"
        )

        _safe_send(
            recipient["email"],
            f"[Action Required] {doc_label} {doc_id} — Approval Needed ({level_label})",
            html, text
        )


# ── 3. Notify submitter: final outcome (approved or rejected) ─────

def _notify_submitter_outcome(req: dict, decision: str, decided_by: str, comment: str) -> None:
    """
    Sent to submitter when the entire chain is approved or any level rejects.
    """
    if not is_mail_configured():
        log.warning("Mail not configured — skipping submitter-outcome notification")
        return

    submitter = _get_user(req.get("created_by", ""))
    if not submitter:
        log.warning("Submitter not found: %s", req.get("created_by"))
        return
    to_email = submitter.get("email", "")
    if not to_email:
        log.warning("Submitter %s has no email — skipping outcome notification",
                    req.get("created_by"))
        return

    doc_label   = DOC_LABELS.get(req.get("document_type", ""), "Document")
    doc_id      = req.get("document_id", "")
    full_name   = submitter.get("full_name") or submitter.get("username", "")
    approval_id = req.get("approval_id", "")
    rule_name   = req.get("rule_name", "")
    amount      = _fmt_amount(req)

    is_approved = decision == "APPROVED"
    icon   = "✅" if is_approved else "❌"
    color  = "#10b981" if is_approved else "#ef4444"
    bg     = "#f0fdf4" if is_approved else "#fef2f2"
    border = "#bbf7d0" if is_approved else "#fecaca"
    grad   = "linear-gradient(135deg,#10b981,#059669)" if is_approved \
             else "linear-gradient(135deg,#ef4444,#b91c1c)"
    title  = f"{doc_label} {decision.capitalize()}"
    subtitle = "All levels approved — document is ready to process" if is_approved \
               else "Approval rejected — please review and resubmit"

    detail_rows = [
        ("Document",    f"{doc_label} — {doc_id}"),
        ("Approval ID", approval_id),
        ("Rule",        rule_name),
        ("Decision",    decision),
        ("Decided by",  decided_by),
        ("Decided at",  f"{datetime.utcnow().strftime('%d %b %Y %H:%M')} UTC"),
    ]
    if amount:
        detail_rows.insert(2, ("Amount", amount))

    comment_block = ""
    if comment:
        comment_block = f"""
        <div style="background:#fef2f2;border:1px solid #fecaca;border-radius:10px;
                    padding:14px 16px;margin-top:16px;font-size:13.5px;color:#991b1b">
          <strong>Reason / Comment:</strong><br>{comment}
        </div>"""

    next_steps = (
        f"<p style='color:#374151;font-size:14px;margin-top:16px'>"
        f"Your {doc_label} has been fully approved and can now be processed "
        f"(e.g. Goods Receipt can be posted).</p>"
    ) if is_approved else (
        f"<p style='color:#374151;font-size:14px;margin-top:16px'>"
        f"Please review the reason provided above, make any necessary corrections, "
        f"and create a new {doc_label} if required.</p>"
    )

    html = f"""<!DOCTYPE html><html><head><meta charset="UTF-8"></head>
<body style="margin:0;padding:0;background:#f3f4f6;font-family:Inter,Arial,sans-serif">
<div style="max-width:580px;margin:32px auto">
  {_header(f'{icon} {title}', subtitle, icon, grad)}
  <div style="background:white;padding:32px 36px;border:1px solid #e5e7eb;border-top:none">
    <p style="color:#374151;font-size:15px;margin-top:0">Hi <strong>{full_name}</strong>,</p>
    <p style="color:#374151;font-size:14px;line-height:1.7">
      Your <strong>{doc_label}</strong>
      <code style="background:#f3f4f6;padding:2px 8px;border-radius:4px">{doc_id}</code>
      has been <strong style="color:{color}">{decision}</strong> by
      <strong>{decided_by}</strong>.
    </p>
    <div style="background:{bg};border:1px solid {border};border-radius:12px;
                padding:16px 20px;margin:20px 0;font-size:15px;font-weight:700;
                color:{color};text-align:center">
      {icon} &nbsp; {decision}
    </div>
    {_detail_box(detail_rows)}
    {comment_block}
    {next_steps}
  </div>
  {_footer()}
</div></body></html>"""

    text = (
        f"ERP Suite — {doc_label} {decision}\n\n"
        f"Hi {full_name},\n\n"
        f"Your {doc_label} {doc_id} has been {decision} by {decided_by}.\n\n"
        f"Approval ID : {approval_id}\n"
        f"Rule        : {rule_name}\n"
        f"Decided by  : {decided_by}\n"
        f"Decided at  : {datetime.utcnow().strftime('%d %b %Y %H:%M')} UTC\n"
        + (f"Reason      : {comment}\n" if comment else "")
        + f"\n— ERP Suite"
    )

    _safe_send(
        to_email,
        f"[{decision}] {doc_label} {doc_id} — Approval {decision.capitalize()}",
        html, text
    )
