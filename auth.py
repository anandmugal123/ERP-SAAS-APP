"""
ERP Auth Module
===============
Handles login/logout, session management, role definitions,
permission checks, and route decorators.
"""

import hashlib
import os
from functools import wraps
from datetime import datetime

from flask import session, redirect, url_for, flash, request
from db import users_col

# ── Permission catalogue ──────────────────────────────────────────────────────

ALL_PERMISSIONS = [
    # Company
    "company.view", "company.edit",
    # Suppliers
    "suppliers.view", "suppliers.create",
    # Products
    "products.view", "products.create",
    # Purchase Orders
    "po.view", "po.create", "po.pdf",
    # Goods Receipt
    "gr.view", "gr.post", "gr.history",
    # Goods Issue
    "gi.view", "gi.post",
    # Stock
    "stock.view",
    # User management
    "users.view", "users.create", "users.edit", "users.delete",
    # Workflow & Approvals
    "workflow.view", "workflow.approve", "workflow.admin",
    # Customers & Sales
    "customers.view", "customers.create", "customers.edit",
    "so.view", "so.create", "so.approve",
    "invoice.view", "invoice.create", "invoice.pdf",
    "dn.view", "dn.create",
    # Accounts Payable / Receivable
    "ap.view", "ap.create", "ap.pay",
    "ar.view", "ar.receive",
    # General Ledger
    "gl.view", "gl.post",
    # HR & Payroll
    "hr.view", "hr.create", "hr.edit",
    "payroll.view", "payroll.process",
    # Fixed Assets
    "assets.view", "assets.create", "assets.depreciate",
    # Warehouse & Batch
    "warehouse.view", "warehouse.manage",
    "batch.view", "batch.create",
    # GST
    "gst.view", "gst.file",
    # Reports
    "reports.view", "reports.export",
]

# Complete role defaults — every role gets ALL permissions it needs from the start
ROLE_DEFAULTS = {
    "admin": list(ALL_PERMISSIONS),
    "procurement": [
        "company.view",
        "suppliers.view", "suppliers.create",
        "products.view", "products.create",
        "po.view", "po.create", "po.pdf",
        "gr.view", "gr.history", "stock.view",
        "workflow.view", "workflow.approve",
        # Sales
        "customers.view", "customers.create", "customers.edit",
        "so.view", "so.create",
        "invoice.view", "invoice.create", "invoice.pdf",
        "dn.view",
        # Finance
        "ap.view", "ap.create", "ap.pay",
        "ar.view", "ar.receive",
        # Reporting
        "gl.view",
        "gst.view",
        "reports.view", "reports.export",
        "warehouse.view",
        "batch.view",
    ],
    "warehouse": [
        "company.view",
        "products.view",
        "po.view",
        "gr.view", "gr.post", "gr.history",
        "gi.view", "gi.post",
        "stock.view",
        "workflow.view", "workflow.approve",
        "dn.view", "dn.create",
        "batch.view", "batch.create",
        "warehouse.view", "warehouse.manage",
        "reports.view",
    ],
    "viewer": [
        "company.view",
        "suppliers.view",
        "products.view",
        "po.view",
        "gr.history",
        "stock.view",
        "workflow.view",
        "customers.view",
        "so.view",
        "invoice.view",
        "dn.view",
        "ap.view",
        "ar.view",
        "gl.view",
        "hr.view",
        "payroll.view",
        "assets.view",
        "warehouse.view",
        "batch.view",
        "gst.view",
        "reports.view",
    ],
}

ROLE_LABELS = {
    "admin":       ("Admin",       "danger"),
    "procurement": ("Procurement", "primary"),
    "warehouse":   ("Warehouse",   "success"),
    "viewer":      ("Viewer",      "secondary"),
}

# ── Password hashing ──────────────────────────────────────────────────────────

def hash_password(password: str) -> str:
    salt = os.urandom(16).hex()
    h = hashlib.sha256(f"{salt}{password}".encode()).hexdigest()
    return f"{salt}:{h}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt, h = stored.split(":", 1)
        return hashlib.sha256(f"{salt}{password}".encode()).hexdigest() == h
    except Exception:
        return False


# ── Bootstrap & migration ─────────────────────────────────────────────────────

def ensure_admin_exists():
    """Create default admin if no users exist."""
    if users_col.count_documents({}) == 0:
        users_col.insert_one({
            "username":   "admin",
            "full_name":  "System Administrator",
            "email":      "admin@erp.local",
            "password":   hash_password("admin123"),
            "role":       "admin",
            "permissions": list(ALL_PERMISSIONS),
            "is_active":  True,
            "created_at": datetime.utcnow(),
            "created_by": "system",
        })


def migrate_permissions():
    """
    Run on every startup — syncs every user's permissions to match their
    current role defaults. This ensures new permissions added to ROLE_DEFAULTS
    are automatically granted to existing users with that role.
    Admin users always receive ALL permissions.
    Non-destructive: never removes permissions, only adds missing ones.
    """
    for user in users_col.find({}):
        role         = user.get("role", "viewer")
        current      = set(user.get("permissions", []))

        # Admin always gets everything
        if role == "admin":
            target = set(ALL_PERMISSIONS)
        else:
            target = set(ROLE_DEFAULTS.get(role, []))

        missing = target - current
        if missing:
            users_col.update_one(
                {"_id": user["_id"]},
                {"$set": {"permissions": list(target | current)}}
            )


# ── Session helpers ───────────────────────────────────────────────────────────

def login_user(user: dict):
    from datetime import datetime as _dt
    role = user.get("role", "viewer")

    # Always build permissions fresh from role defaults + any extras stored on user
    # This means a role change or permission migration takes effect on next login
    if role == "admin":
        effective_perms = list(ALL_PERMISSIONS)
    else:
        role_perms  = set(ROLE_DEFAULTS.get(role, []))
        stored_perms = set(user.get("permissions", []))
        # Union: role defaults + any extra perms explicitly granted to this user
        effective_perms = list(role_perms | stored_perms)

    session.clear()
    session["user_id"]     = str(user.get("_id", ""))
    session["username"]    = user.get("username", "")
    session["full_name"]   = user.get("full_name", "")
    session["role"]        = role
    session["permissions"] = effective_perms
    session["logged_in"]   = True
    session["tenant_id"]   = user.get("tenant_id", "TEN00001")
    session["tenant_name"] = user.get("tenant_name", "ERP Suite")
    session["last_active"] = _dt.utcnow().isoformat()


def logout_user():
    session.clear()


def current_user() -> dict | None:
    if not session.get("logged_in"):
        return None
    return {
        "username":    session.get("username"),
        "full_name":   session.get("full_name"),
        "role":        session.get("role"),
        "permissions": session.get("permissions", []),
    }


def has_permission(perm: str) -> bool:
    # Admins always have all permissions regardless of stored list
    if session.get("role") == "admin":
        return True
    return perm in session.get("permissions", [])


def is_admin() -> bool:
    return session.get("role") == "admin"


# ── Decorators ────────────────────────────────────────────────────────────────

def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("logged_in"):
            flash("Please log in to access this page.", "warning")
            return redirect(url_for("auth.login", next=request.path))
        return f(*args, **kwargs)
    return decorated


def permission_required(perm: str):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            if not session.get("logged_in"):
                flash("Please log in to access this page.", "warning")
                return redirect(url_for("auth.login", next=request.path))
            if not has_permission(perm):
                # Flash and redirect back to dashboard with clear message
                role = session.get("role", "unknown")
                flash(f"Access denied — your role ({role}) does not have the '{perm}' permission.", "danger")
                return redirect(url_for("index"))
            return f(*args, **kwargs)
        return decorated
    return decorator


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("logged_in"):
            flash("Please log in to access this page.", "warning")
            return redirect(url_for("auth.login"))
        if not is_admin():
            flash("This area is restricted to administrators.", "danger")
            return redirect(url_for("index"))
        return f(*args, **kwargs)
    return decorated

# ALL_PERMISSIONS and ROLE_DEFAULTS are fully defined above — no extension needed
