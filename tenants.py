"""
tenants.py
==========
Phase 2 — Multi-Tenancy
  - Tenant model (each customer org is a tenant)
  - Tenant middleware: injects tenant_id into every request
  - Tenant-aware DB helpers that auto-filter by tenant_id
  - Tenant registration / onboarding
  - Plan enforcement
"""

import secrets
import logging
from datetime import datetime, timedelta
from functools import wraps
from flask import (session, request, redirect, url_for,
                   flash, g, abort, current_app)
from db import db

logger = logging.getLogger(__name__)

# ── Collections ───────────────────────────────────────────────────
tenants_col      = db["tenants"]
tenant_usage_col = db["tenant_usage"]

# ── Plan definitions ──────────────────────────────────────────────
PLANS = {
    "free": {
        "name":          "Free",
        "price_monthly": 0,
        "max_users":     1,
        "max_products":  50,
        "max_pos":       100,
        "modules":       ["procurement", "inventory", "reports"],
        "api_access":    False,
        "workflow":      False,
        "support":       "community",
    },
    "starter": {
        "name":          "Starter",
        "price_monthly": 1999,   # ₹1,999/month
        "max_users":     5,
        "max_products":  500,
        "max_pos":       1000,
        "modules":       ["procurement", "sales", "inventory",
                          "finance", "gst", "reports", "workflow"],
        "api_access":    True,
        "workflow":      True,
        "support":       "email",
    },
    "business": {
        "name":          "Business",
        "price_monthly": 4999,   # ₹4,999/month
        "max_users":     25,
        "max_products":  -1,     # unlimited
        "max_pos":       -1,
        "modules":       ["all"],
        "api_access":    True,
        "workflow":      True,
        "support":       "priority",
    },
    "enterprise": {
        "name":          "Enterprise",
        "price_monthly": -1,     # custom pricing
        "max_users":     -1,
        "max_products":  -1,
        "max_pos":       -1,
        "modules":       ["all"],
        "api_access":    True,
        "workflow":      True,
        "sso":           True,
        "support":       "dedicated",
    },
}


# ── Tenant helpers ────────────────────────────────────────────────

def get_next_tenant_id() -> str:
    from db import get_next_sequence
    return f"TEN{get_next_sequence('tenant_id'):05d}"


def create_tenant(name: str, email: str, plan: str = "starter",
                  trial_days: int = 14) -> dict:
    """Create a new tenant with a trial period."""
    tenant_id = get_next_tenant_id()
    now = datetime.utcnow()
    doc = {
        "tenant_id":       tenant_id,
        "name":            name,
        "email":           email,
        "plan":            plan,
        "status":          "trial",    # trial | active | suspended | cancelled
        "trial_ends_at":   now + timedelta(days=trial_days),
        "subscription_id": None,
        "created_at":      now,
        "settings": {
            "timezone":  "Asia/Kolkata",
            "currency":  "INR",
            "date_fmt":  "%d/%m/%Y",
            "gst_state": "",
        },
        "usage": {
            "users": 0, "products": 0, "pos": 0,
        },
    }
    tenants_col.insert_one(doc)
    logger.info(f"Tenant created: {tenant_id} ({name}) on {plan} plan")
    return doc


def get_tenant(tenant_id: str) -> dict | None:
    return tenants_col.find_one({"tenant_id": tenant_id}, {"_id": 0})


def get_current_tenant() -> dict | None:
    tid = session.get("tenant_id")
    if not tid:
        return None
    return get_tenant(tid)


def require_tenant(f):
    """Decorator: ensure a valid tenant is in session."""
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("tenant_id"):
            flash("No organisation selected.", "danger")
            return redirect(url_for("auth.login"))
        tenant = get_current_tenant()
        if not tenant:
            flash("Organisation not found.", "danger")
            return redirect(url_for("auth.login"))
        if tenant.get("status") == "suspended":
            return redirect(url_for("tenant.suspended"))
        if tenant.get("status") == "cancelled":
            return redirect(url_for("tenant.cancelled"))
        g.tenant = tenant
        return f(*args, **kwargs)
    return decorated


def require_plan(plan_name: str):
    """Decorator: ensure tenant is on a given plan or higher."""
    plan_order = ["free", "starter", "business", "enterprise"]
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            tenant = g.get("tenant") or get_current_tenant()
            if not tenant:
                abort(403, "No active organisation.")
            current = tenant.get("plan", "free")
            if plan_order.index(current) < plan_order.index(plan_name):
                flash(f"This feature requires the {plan_name.title()} plan or higher. "
                      f"Please upgrade your subscription.", "warning")
                return redirect(url_for("tenant.upgrade"))
            return f(*args, **kwargs)
        return decorated
    return decorator


def check_usage_limit(tenant: dict, resource: str) -> tuple[bool, str]:
    """Check if tenant has exceeded usage limits for a resource.
    Returns (allowed, message).
    """
    plan = PLANS.get(tenant.get("plan", "free"), PLANS["free"])
    limit = plan.get(f"max_{resource}", 0)
    if limit == -1:  # unlimited
        return True, ""
    current = tenant.get("usage", {}).get(resource, 0)
    if current >= limit:
        return False, (f"You've reached the {resource} limit ({limit}) for your "
                       f"{plan['name']} plan. Please upgrade to add more.")
    return True, ""


def increment_usage(tenant_id: str, resource: str, delta: int = 1):
    """Increment tenant usage counter."""
    tenants_col.update_one(
        {"tenant_id": tenant_id},
        {"$inc": {f"usage.{resource}": delta}}
    )


# ── Tenant-Aware DB Query Helper ──────────────────────────────────

def tenant_query(base_query: dict = None) -> dict:
    """Return a query dict with tenant_id injected from session."""
    tid = session.get("tenant_id", "__no_tenant__")
    q   = base_query.copy() if base_query else {}
    q["tenant_id"] = tid
    return q


def inject_tenant_id(doc: dict) -> dict:
    """Add tenant_id to a document before inserting."""
    tid = session.get("tenant_id", "__no_tenant__")
    return {**doc, "tenant_id": tid}


# ── Tenant Blueprint ──────────────────────────────────────────────

from flask import Blueprint, render_template

tenant_bp = Blueprint("tenant", __name__, url_prefix="/tenant")


@tenant_bp.route("/suspended")
def suspended():
    return render_template("tenant/suspended.html"), 403


@tenant_bp.route("/cancelled")
def cancelled():
    return render_template("tenant/cancelled.html"), 404


@tenant_bp.route("/upgrade")
def upgrade():
    plans = PLANS
    current_tenant = get_current_tenant()
    return render_template("tenant/upgrade.html",
                           plans=plans, tenant=current_tenant)


@tenant_bp.route("/settings", methods=["GET", "POST"])
def settings():
    from auth import login_required, admin_required
    tenant = get_current_tenant()
    if not tenant:
        return redirect(url_for("auth.login"))
    if request.method == "POST":
        f = request.form
        tenants_col.update_one(
            {"tenant_id": tenant["tenant_id"]},
            {"$set": {
                "name":                  f.get("name", tenant["name"]),
                "settings.timezone":     f.get("timezone", "Asia/Kolkata"),
                "settings.currency":     f.get("currency", "INR"),
                "settings.gst_state":    f.get("gst_state", ""),
                "updated_at":            datetime.utcnow(),
            }}
        )
        flash("Organisation settings updated.", "success")
        return redirect(url_for("tenant.settings"))
    return render_template("tenant/settings.html", tenant=tenant, plans=PLANS)


@tenant_bp.route("/register", methods=["GET", "POST"])
def register():
    """Public signup endpoint — creates tenant + admin user."""
    if request.method == "POST":
        f            = request.form
        org_name     = f.get("org_name", "").strip()
        email        = f.get("email", "").strip()
        username     = f.get("username", "").strip().lower()
        password     = f.get("password", "")
        plan         = f.get("plan", "starter")

        errors = []
        if not org_name: errors.append("Organisation name is required.")
        if not email:    errors.append("Email is required.")
        if not username: errors.append("Username is required.")
        if len(password) < 8: errors.append("Password must be at least 8 characters.")
        if tenants_col.find_one({"email": email}):
            errors.append("An account with this email already exists.")

        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("tenant/register.html", plans=PLANS,
                                   form_data=f)

        # Create tenant
        tenant = create_tenant(org_name, email, plan=plan, trial_days=14)
        tid    = tenant["tenant_id"]

        # Create admin user for this tenant
        from auth import hash_password
        from db import users_col, get_next_sequence
        from auth import ALL_PERMISSIONS, ROLE_DEFAULTS

        users_col.insert_one({
            "username":   username,
            "full_name":  f.get("full_name", "").strip(),
            "email":      email,
            "password":   hash_password(password),
            "role":       "admin",
            "permissions": list(ALL_PERMISSIONS),
            "tenant_id":  tid,
            "is_active":  True,
            "created_at": datetime.utcnow(),
        })

        # Auto-login
        session.clear()
        session["logged_in"]  = True
        session["username"]   = username
        session["role"]       = "admin"
        session["permissions"] = list(ALL_PERMISSIONS)
        session["tenant_id"]  = tid
        session["tenant_name"] = org_name

        flash(f"Welcome to ERP Suite! Your 14-day free trial has started. "
              f"Set up your company details to get started.", "success")
        return redirect(url_for("index"))

    return render_template("tenant/register.html", plans=PLANS, form_data={})
