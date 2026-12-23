"""
app.py — ERP Suite
==================
SaaS-ready Flask application with:
  - Multi-tenancy
  - CSRF protection
  - Security headers + rate limiting
  - OAuth2 / SSO / 2FA
  - Subscription billing
  - 116+ routes across 19 blueprints
"""

import logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)

from flask import Flask, render_template, session, redirect, url_for, request
from config import Config
from db import (purchase_orders_col, suppliers_col, products_col, stock_col,
                customers_col, sales_invoices_col, ap_invoices_col,
                employees_col, approval_requests_col)
from auth import (login_required, ensure_admin_exists, migrate_permissions,
                  has_permission, is_admin, current_user)
import os

app = Flask(__name__)
app.config.from_object(Config)
app.secret_key = Config.SECRET_KEY
os.makedirs(Config.PDF_DIR, exist_ok=True)

# ── Phase 1: Security ─────────────────────────────────────────────
from security import init_security
init_security(app)

# ── Phase 3: Session timeout ──────────────────────────────────────
from oauth import enforce_session_timeout
enforce_session_timeout(app)

# ── Phase 4: Trial/billing enforcement ───────────────────────────
from billing import check_trial_expiry
check_trial_expiry(app)

# ── Register all blueprints ───────────────────────────────────────
from routes.auth_routes      import auth_bp
from routes.suppliers        import suppliers_bp
from routes.products         import products_bp
from routes.purchase_order   import po_bp
from routes.inventory        import inventory_bp
from routes.workflow_routes  import wf_bp
from routes.customers        import cust_bp
from routes.sales            import so_bp
from routes.accounts_payable import ap_bp
from routes.general_ledger   import gl_bp
from routes.hr               import hr_bp
from routes.other_modules    import assets_bp, gst_bp, warehouse_bp, reports_bp
from routes.api              import api_bp
from routes.reorder          import reorder_bp, notify_bp, transfer_bp, settings_bp
from tenants                 import tenant_bp
from oauth                   import oauth_bp
from billing                 import billing_bp
from routes.enterprise       import enterprise_bp
from routes.compliance       import compliance_bp
from routes.hr_extended      import hr_ext_bp
from routes.advanced         import advanced_bp
from routes.documents        import docs_bp
from routes.financials       import fin_bp

for bp in [
    auth_bp, suppliers_bp, products_bp, po_bp, inventory_bp,
    wf_bp, cust_bp, so_bp, ap_bp, gl_bp, hr_bp,
    assets_bp, gst_bp, warehouse_bp, reports_bp,
    api_bp, reorder_bp, notify_bp, transfer_bp, settings_bp,
    tenant_bp, oauth_bp, billing_bp,
    enterprise_bp, compliance_bp, hr_ext_bp, advanced_bp,
    docs_bp, fin_bp,
]:
    app.register_blueprint(bp)


# ── Context processor ─────────────────────────────────────────────
@app.context_processor
def inject_globals():
    from datetime import datetime as _dt
    user = current_user()

    pending_count = 0
    unread_notifs = 0
    tenant_info   = {}

    if user:
        try:
            from workflow import get_pending_for_user
            pending_count = len(get_pending_for_user(user["username"]))
        except Exception:
            pass

        try:
            from db import db as _db
            _nc = _db["notifications"]
            role  = session.get("role", "viewer")
            uname = session.get("username", "")
            unread_notifs = _nc.count_documents({
                "for_roles": {"$in": [role, "all"]},
                "read_by":   {"$nin": [uname]},
            })
        except Exception:
            pass

        try:
            from tenants import get_current_tenant, PLANS
            from datetime import datetime as _dtt
            t = get_current_tenant()
            if t:
                plan = PLANS.get(t.get("plan", "free"), {})
                trial_end = t.get("trial_ends_at")
                trial_ends_str = ""
                trial_days_left = None
                if trial_end and isinstance(trial_end, _dtt):
                    trial_ends_str = trial_end.strftime("%d %b %Y")
                    trial_days_left = max(0, (trial_end.date() - _dtt.utcnow().date()).days)
                tenant_info = {
                    "tenant_id":      t.get("tenant_id"),
                    "tenant_name":    t.get("name", ""),
                    "plan":           t.get("plan", "free"),
                    "plan_name":      plan.get("name", "Free"),
                    "status":         t.get("status", "trial"),
                    "trial_ends_str": trial_ends_str,
                    "trial_days_left": trial_days_left,
                }
        except Exception:
            pass

    return {
        "current_user":      user,
        "is_admin":          is_admin(),
        "has_permission":    has_permission,
        "session_role":      session.get("role", ""),
        "pending_approvals": pending_count,
        "unread_notifs":     unread_notifs,
        "tenant":            tenant_info,
        "now":               _dt.utcnow().strftime("%Y-%m-%d"),
        "csrf_token":        lambda: session.get("_csrf_token", ""),
    }


# ── Dashboard ─────────────────────────────────────────────────────
@app.route("/")
@login_required
def index():
    total_pos       = purchase_orders_col.count_documents({})
    total_suppliers = suppliers_col.count_documents({})
    total_products  = products_col.count_documents({})
    total_customers = customers_col.count_documents({})

    low_stock_count = 0
    for s in stock_col.find({}, {"_id": 0}):
        prod = products_col.find_one(
            {"product_id": s.get("product_id")}, {"_id": 0}) or {}
        if s.get("quantity", 0) < prod.get("min_stock", 0):
            low_stock_count += 1

    ar_pipeline = list(sales_invoices_col.aggregate([
        {"$group": {"_id": None, "total": {"$sum": "$balance_due"}}}]))
    ar_outstanding = ar_pipeline[0]["total"] if ar_pipeline else 0

    ap_pipeline = list(ap_invoices_col.aggregate([
        {"$match": {"status": {"$ne": "PAID"}}},
        {"$group": {"_id": None, "total": {"$sum": "$balance_due"}}}]))
    ap_outstanding = ap_pipeline[0]["total"] if ap_pipeline else 0

    total_employees = employees_col.count_documents({"status": "Active"})

    from workflow import get_pending_for_user
    pending_mine = get_pending_for_user(session.get("username", ""))
    pending_all  = approval_requests_col.count_documents({"status": "PENDING"})
    recent_pos   = list(purchase_orders_col.find(
        {}, {"_id": 0}).sort("created_at", -1).limit(5))

    stats = {
        "total_pos":              total_pos,
        "total_suppliers":        total_suppliers,
        "total_products":         total_products,
        "total_customers":        total_customers,
        "low_stock_count":        low_stock_count,
        "ar_outstanding":         ar_outstanding,
        "ap_outstanding":         ap_outstanding,
        "total_employees":        total_employees,
        "pending_approvals_mine": len(pending_mine),
        "pending_approvals_all":  pending_all,
    }
    return render_template("index.html", stats=stats,
                           recent_pos=recent_pos,
                           pending_mine=pending_mine[:3])


# ── Error handlers ────────────────────────────────────────────────

# ── Debug route — shows session info to diagnose permission issues ──────────
@app.route("/debug/session")
def debug_session():
    from flask import jsonify
    if not session.get("logged_in"):
        return jsonify({"error": "Not logged in"}), 401
    from auth import ALL_PERMISSIONS, ROLE_DEFAULTS
    role = session.get("role", "")
    perms = session.get("permissions", [])
    role_expected = ROLE_DEFAULTS.get(role, [])
    missing = [p for p in role_expected if p not in perms]
    return jsonify({
        "username":          session.get("username"),
        "role":              role,
        "tenant_id":         session.get("tenant_id"),
        "permissions_count": len(perms),
        "permissions":       sorted(perms),
        "role_should_have":  sorted(role_expected),
        "missing_from_session": sorted(missing),
        "is_admin":          role == "admin",
    })

@app.errorhandler(403)
def forbidden(e):
    return render_template("errors/403.html", error=str(e)), 403

@app.errorhandler(404)
def not_found(e):
    return render_template("errors/404.html", error=str(e)), 404

@app.errorhandler(429)
def rate_limited(e):
    return render_template("errors/429.html", error=str(e)), 429

@app.errorhandler(500)
def server_error(e):
    return render_template("errors/500.html", error=str(e)), 500


# ── Startup ───────────────────────────────────────────────────────
if __name__ == "__main__":
    ensure_admin_exists()
    migrate_permissions()
    # Create default tenant if none exists (single-tenant / on-prem mode)
    from tenants import tenants_col, create_tenant
    if tenants_col.count_documents({}) == 0:
        create_tenant("Default Organisation", "admin@erpsuite.local",
                      plan="enterprise", trial_days=36500)  # 100 years = on-prem
        from db import users_col
        users_col.update_many(
            {"tenant_id": {"$exists": False}},
            {"$set": {"tenant_id": "TEN00001", "tenant_name": "Default Organisation"}}
        )

    app.run(debug=Config.DEBUG, port=5000, host="0.0.0.0")
