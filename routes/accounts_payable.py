from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from datetime import datetime
from db import (ap_invoices_col, ap_payments_col, purchase_orders_col,
                suppliers_col, get_next_ap_id, gst_transactions_col)
from auth import login_required, permission_required

ap_bp = Blueprint("ap", __name__, url_prefix="/accounts-payable")

STATUS_COLORS = {"UNPAID":"danger","PARTIAL":"warning","PAID":"success","OVERDUE":"danger"}


@ap_bp.route("/")
@login_required
@permission_required("ap.view")
def dashboard():
    invoices = list(ap_invoices_col.find({}, {"_id": 0}).sort("due_date", 1))
    total_outstanding = sum(i.get("balance_due", 0) for i in invoices if i.get("status") != "PAID")
    overdue = [i for i in invoices if i.get("status") not in ("PAID",) and
               i.get("due_date", "") < datetime.utcnow().strftime("%Y-%m-%d")]
    return render_template("ap/dashboard.html", invoices=invoices,
                           total_outstanding=total_outstanding, overdue=overdue,
                           status_colors=STATUS_COLORS)


@ap_bp.route("/invoices/create", methods=["GET", "POST"])
@login_required
@permission_required("ap.create")
def create_invoice():
    suppliers = list(suppliers_col.find({}, {"_id": 0}))
    pos       = list(purchase_orders_col.find({"status": {"$in": ["RECEIVED","PARTIAL"]}}, {"_id": 0}))
    if request.method == "POST":
        f = request.form
        gross = float(f.get("gross_total", 0) or 0)
        tax   = float(f.get("tax_amount", 0) or 0)
        ap_id = get_next_ap_id()
        doc = {
            "ap_id":         ap_id,
            "supplier_id":   f.get("supplier_id"),
            "po_id":         f.get("po_id", ""),
            "invoice_no":    f.get("invoice_no", "").strip(),
            "invoice_date":  f.get("invoice_date") or datetime.utcnow().strftime("%Y-%m-%d"),
            "due_date":      f.get("due_date", ""),
            "description":   f.get("description", "").strip(),
            "subtotal":      float(f.get("subtotal", 0) or 0),
            "tax_type":      f.get("tax_type", "IGST"),
            "tax_rate":      float(f.get("tax_rate", 18) or 18),
            "tax_amount":    tax,
            "gross_total":   gross,
            "paid_amount":   0,
            "balance_due":   gross,
            "status":        "UNPAID",
            "created_by":    session.get("username"),
            "created_at":    datetime.utcnow(),
        }
        ap_invoices_col.insert_one(doc)
        supplier = suppliers_col.find_one({"supplier_id": f.get("supplier_id")}, {"_id": 0}) or {}
        gst_transactions_col.insert_one({
            "type": "INPUT", "ref_id": ap_id, "ref_type": "ap_invoice",
            "supplier_id": f.get("supplier_id"), "gstin": supplier.get("gst_number",""),
            "tax_type": f.get("tax_type","IGST"), "tax_rate": float(f.get("tax_rate",18) or 18),
            "taxable_amount": float(f.get("subtotal",0) or 0), "tax_amount": tax,
            "date": datetime.utcnow(),
        })
        flash(f"AP Invoice {ap_id} recorded.", "success")
        return redirect(url_for("ap.dashboard"))
    return render_template("ap/create_invoice.html", suppliers=suppliers, pos=pos)


@ap_bp.route("/invoices/<ap_id>/pay", methods=["POST"])
@login_required
@permission_required("ap.pay")
def make_payment(ap_id):
    inv = ap_invoices_col.find_one({"ap_id": ap_id})
    if not inv:
        flash("AP Invoice not found.", "danger")
        return redirect(url_for("ap.dashboard"))
    amount = float(request.form.get("amount", 0) or 0)
    method = request.form.get("method", "Bank Transfer")
    ref    = request.form.get("reference", "")
    new_paid = round(inv.get("paid_amount", 0) + amount, 2)
    balance  = round(inv["gross_total"] - new_paid, 2)
    status   = "PAID" if balance <= 0 else "PARTIAL"
    ap_invoices_col.update_one({"ap_id": ap_id}, {"$set": {
        "paid_amount": new_paid, "balance_due": max(balance, 0), "status": status,
    }})
    ap_payments_col.insert_one({
        "ap_id": ap_id, "supplier_id": inv["supplier_id"],
        "amount": amount, "method": method, "reference": ref,
        "paid_by": session.get("username"), "paid_at": datetime.utcnow(),
    })
    flash(f"Payment of ₹{amount:,.2f} recorded.", "success")
    return redirect(url_for("ap.dashboard"))


@ap_bp.route("/aging")
@login_required
@permission_required("ap.view")
def aging_report():
    from datetime import timedelta
    today = datetime.utcnow().date()
    invoices = list(ap_invoices_col.find({"status": {"$ne": "PAID"}}, {"_id": 0}))
    buckets = {"current": [], "1_30": [], "31_60": [], "61_90": [], "90_plus": []}
    for inv in invoices:
        due = inv.get("due_date", "")
        if not due:
            buckets["current"].append(inv)
            continue
        try:
            days_over = (today - datetime.strptime(due, "%Y-%m-%d").date()).days
        except Exception:
            days_over = 0
        if days_over <= 0:     buckets["current"].append(inv)
        elif days_over <= 30:  buckets["1_30"].append(inv)
        elif days_over <= 60:  buckets["31_60"].append(inv)
        elif days_over <= 90:  buckets["61_90"].append(inv)
        else:                  buckets["90_plus"].append(inv)
    return render_template("ap/aging.html", buckets=buckets)
