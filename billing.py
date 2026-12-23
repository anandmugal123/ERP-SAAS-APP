"""
billing.py
==========
Phase 4 — Subscription Billing
  - Razorpay integration for Indian market (primary)
  - Stripe integration (international)
  - Plan management, upgrades, downgrades
  - Invoice generation
  - Trial management & expiry enforcement
"""

import hmac
import hashlib
import logging
import os
from datetime import datetime, timedelta
from flask import (Blueprint, request, redirect, url_for,
                   flash, render_template, session, jsonify, abort)
from db import db
from tenants import tenants_col, PLANS, get_current_tenant

logger = logging.getLogger(__name__)

billing_bp = Blueprint("billing", __name__, url_prefix="/billing")

subscriptions_col   = db["subscriptions"]
billing_invoices_col = db["billing_invoices"]
payments_col        = db["billing_payments"]


# ── Razorpay helper ───────────────────────────────────────────────

def _get_razorpay():
    """Return configured Razorpay client or None."""
    key_id     = os.environ.get("RAZORPAY_KEY_ID", "")
    key_secret = os.environ.get("RAZORPAY_KEY_SECRET", "")
    if not key_id or not key_secret:
        return None, None, None
    try:
        import razorpay
        client = razorpay.Client(auth=(key_id, key_secret))
        return client, key_id, key_secret
    except ImportError:
        logger.warning("razorpay package not installed. Run: pip install razorpay")
        return None, None, None


def _verify_razorpay_signature(order_id: str, payment_id: str,
                                signature: str, key_secret: str) -> bool:
    msg  = f"{order_id}|{payment_id}".encode()
    dig  = hmac.new(key_secret.encode(), msg, hashlib.sha256).hexdigest()
    return hmac.compare_digest(dig, signature)


# ── Plans & Pricing ───────────────────────────────────────────────

@billing_bp.route("/plans")
def plans():
    tenant = get_current_tenant()
    return render_template("billing/plans.html", plans=PLANS, tenant=tenant)


@billing_bp.route("/subscribe/<plan_name>", methods=["GET", "POST"])
def subscribe(plan_name):
    if plan_name not in PLANS:
        abort(404)
    if not session.get("logged_in"):
        return redirect(url_for("auth.login"))

    tenant = get_current_tenant()
    if not tenant:
        return redirect(url_for("auth.login"))

    plan       = PLANS[plan_name]
    price      = plan.get("price_monthly", 0)
    rz, key_id, key_secret = _get_razorpay()

    if request.method == "POST":
        if price == 0:
            # Free plan — no payment needed
            _activate_subscription(tenant["tenant_id"], plan_name, "free")
            flash(f"Switched to {plan['name']} plan.", "success")
            return redirect(url_for("index"))

        if not rz:
            flash("Payment gateway not configured. Contact support to upgrade.", "warning")
            return redirect(url_for("billing.plans"))

        try:
            # Create Razorpay order (amount in paise)
            order = rz.order.create({
                "amount":   price * 100,
                "currency": "INR",
                "receipt":  f"erp_{tenant['tenant_id']}_{plan_name}",
                "notes": {
                    "tenant_id": tenant["tenant_id"],
                    "plan":      plan_name,
                },
            })
            return render_template("billing/checkout.html",
                                   order=order, plan=plan, plan_name=plan_name,
                                   tenant=tenant, key_id=key_id)
        except Exception as e:
            logger.error(f"Razorpay order creation failed: {e}")
            flash("Payment initiation failed. Please try again.", "danger")

    return render_template("billing/subscribe.html",
                           plan=plan, plan_name=plan_name,
                           tenant=tenant, key_id=key_id, has_payment=bool(rz))


@billing_bp.route("/payment/verify", methods=["POST"])
def verify_payment():
    """Razorpay payment success callback."""
    _, key_id, key_secret = _get_razorpay()
    tenant = get_current_tenant()
    if not tenant:
        return jsonify({"error": "No tenant"}), 400

    data       = request.get_json() or request.form
    order_id   = data.get("razorpay_order_id", "")
    payment_id = data.get("razorpay_payment_id", "")
    signature  = data.get("razorpay_signature", "")
    plan_name  = data.get("plan", "starter")

    if key_secret and not _verify_razorpay_signature(
            order_id, payment_id, signature, key_secret):
        logger.warning(f"Payment signature invalid for tenant {tenant['tenant_id']}")
        flash("Payment verification failed. Contact support.", "danger")
        return redirect(url_for("billing.plans"))

    # Record payment and activate subscription
    payments_col.insert_one({
        "tenant_id":  tenant["tenant_id"],
        "order_id":   order_id,
        "payment_id": payment_id,
        "plan":       plan_name,
        "amount":     PLANS.get(plan_name, {}).get("price_monthly", 0),
        "currency":   "INR",
        "status":     "captured",
        "paid_at":    datetime.utcnow(),
    })
    _activate_subscription(tenant["tenant_id"], plan_name, payment_id)
    flash(f"Payment successful! Your {PLANS[plan_name]['name']} plan is now active.", "success")
    return redirect(url_for("index"))


def _activate_subscription(tenant_id: str, plan_name: str, payment_ref: str):
    now = datetime.utcnow()
    # 1-month subscription, renewable
    subscriptions_col.update_one(
        {"tenant_id": tenant_id},
        {"$set": {
            "plan":           plan_name,
            "status":         "active",
            "started_at":     now,
            "renews_at":      now + timedelta(days=30),
            "payment_ref":    payment_ref,
            "updated_at":     now,
        }},
        upsert=True
    )
    tenants_col.update_one(
        {"tenant_id": tenant_id},
        {"$set": {
            "plan":         plan_name,
            "status":       "active",
            "activated_at": now,
        }}
    )
    logger.info(f"Subscription activated: tenant={tenant_id} plan={plan_name}")


# ── Trial Enforcement ─────────────────────────────────────────────

def check_trial_expiry(app):
    """Trial enforcement hook — DISABLED for on-premises mode.
    All users have unrestricted access regardless of tenant status.
    Re-enable this function when running as a commercial SaaS product.
    """
    @app.before_request
    def _check_trial():
        # On-premises mode: no subscription or trial enforcement
        return


# ── Billing Dashboard ─────────────────────────────────────────────

@billing_bp.route("/dashboard")
def dashboard():
    tenant = get_current_tenant()
    if not tenant:
        return redirect(url_for("auth.login"))
    sub      = subscriptions_col.find_one(
        {"tenant_id": tenant["tenant_id"]}, {"_id": 0})
    invoices = list(billing_invoices_col.find(
        {"tenant_id": tenant["tenant_id"]}, {"_id": 0}).sort("created_at", -1).limit(12))
    pmts     = list(payments_col.find(
        {"tenant_id": tenant["tenant_id"]}, {"_id": 0}).sort("paid_at", -1).limit(12))
    plan     = PLANS.get(tenant.get("plan", "free"), PLANS["free"])
    return render_template("billing/dashboard.html",
                           tenant=tenant, sub=sub, plan=plan,
                           invoices=invoices, payments=pmts, plans=PLANS)


@billing_bp.route("/cancel", methods=["POST"])
def cancel_subscription():
    tenant = get_current_tenant()
    if not tenant:
        return redirect(url_for("auth.login"))
    tenants_col.update_one(
        {"tenant_id": tenant["tenant_id"]},
        {"$set": {"status": "cancelled", "cancelled_at": datetime.utcnow()}}
    )
    subscriptions_col.update_one(
        {"tenant_id": tenant["tenant_id"]},
        {"$set": {"status": "cancelled"}}
    )
    session.clear()
    flash("Your subscription has been cancelled. We're sorry to see you go.", "info")
    return redirect(url_for("auth.login"))
