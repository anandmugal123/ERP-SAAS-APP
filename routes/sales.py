from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from datetime import datetime
from db import (sales_orders_col, sales_invoices_col, delivery_notes_col,
                customers_col, products_col, stock_col,
                get_next_so_id, get_next_inv_id, get_next_dn_id,
                gst_transactions_col)
from auth import login_required, permission_required
from utils.tax import calculate_tax

so_bp = Blueprint("sales", __name__, url_prefix="/sales")

STATUS_COLORS = {"DRAFT":"secondary","CONFIRMED":"primary","INVOICED":"success","CANCELLED":"danger"}


def _parse_lines(form):
    lines, i = [], 1
    while True:
        pid = form.get(f"line_{i}_product_id")
        if not pid: break
        qty   = float(form.get(f"line_{i}_quantity", 0) or 0)
        price = float(form.get(f"line_{i}_unit_price", 0) or 0)
        lines.append({
            "line_no":     i,
            "product_id":  pid,
            "description": form.get(f"line_{i}_description", ""),
            "uom":         form.get(f"line_{i}_uom", ""),
            "quantity":    qty,
            "unit_price":  price,
            "line_total":  round(qty * price, 2),
            "delivered_qty": 0,
            "invoiced_qty":  0,
        })
        i += 1
    return lines


# ── Sales Orders ──────────────────────────────────────────────────

@so_bp.route("/orders")
@login_required
@permission_required("so.view")
def list_so():
    orders = list(sales_orders_col.find({}, {"_id": 0}).sort("created_at", -1))
    return render_template("sales/so_list.html", orders=orders, status_colors=STATUS_COLORS)


@so_bp.route("/orders/create", methods=["GET", "POST"])
@login_required
@permission_required("so.create")
def create_so():
    customers = list(customers_col.find({"is_active": True}, {"_id": 0}))
    products  = list(products_col.find({}, {"_id": 0}))
    if request.method == "POST":
        f     = request.form
        lines = _parse_lines(f)
        if not lines:
            flash("At least one line item required.", "danger")
            return render_template("sales/so_form.html", customers=customers, products=products, so={})
        subtotal = round(sum(l["line_total"] for l in lines), 2)
        tax_info = calculate_tax(subtotal, f.get("tax_type","IGST"), float(f.get("tax_rate",18) or 18))
        doc = {
            "so_id":        get_next_so_id(),
            "customer_id":  f.get("customer_id"),
            "order_date":   f.get("order_date") or datetime.utcnow().strftime("%Y-%m-%d"),
            "delivery_date": f.get("delivery_date",""),
            "payment_terms": f.get("payment_terms","30"),
            "tax_type":     f.get("tax_type","IGST"),
            "tax_rate":     float(f.get("tax_rate",18) or 18),
            "line_items":   lines,
            "subtotal":     subtotal,
            "tax_amount":   tax_info["tax_amount"],
            "gross_total":  tax_info["gross_total"],
            "notes":        f.get("notes",""),
            "status":       "CONFIRMED",
            "approval_status": "NONE",
            "created_by":   session.get("username"),
            "created_at":   datetime.utcnow(),
        }
        sales_orders_col.insert_one(doc)
        flash(f"Sales Order {doc['so_id']} created.", "success")
        return redirect(url_for("sales.view_so", so_id=doc["so_id"]))
    return render_template("sales/so_form.html", customers=customers, products=products, so={})


@so_bp.route("/orders/<so_id>")
@login_required
@permission_required("so.view")
def view_so(so_id):
    so = sales_orders_col.find_one({"so_id": so_id}, {"_id": 0})
    if not so:
        flash("Sales Order not found.", "danger")
        return redirect(url_for("sales.list_so"))
    customer  = customers_col.find_one({"customer_id": so["customer_id"]}, {"_id": 0}) or {}
    invoices  = list(sales_invoices_col.find({"so_id": so_id}, {"_id": 0}))
    deliveries = list(delivery_notes_col.find({"so_id": so_id}, {"_id": 0}))
    return render_template("sales/so_view.html", so=so, customer=customer,
                           invoices=invoices, deliveries=deliveries,
                           status_colors=STATUS_COLORS)


# ── Sales Invoices ────────────────────────────────────────────────

@so_bp.route("/invoices")
@login_required
@permission_required("invoice.view")
def list_invoices():
    invoices = list(sales_invoices_col.find({}, {"_id": 0}).sort("created_at", -1))
    return render_template("sales/invoice_list.html", invoices=invoices)


@so_bp.route("/invoices/create/<so_id>", methods=["GET", "POST"])
@login_required
@permission_required("invoice.create")
def create_invoice(so_id):
    so = sales_orders_col.find_one({"so_id": so_id}, {"_id": 0})
    if not so:
        flash("Sales Order not found.", "danger")
        return redirect(url_for("sales.list_so"))
    customer = customers_col.find_one({"customer_id": so["customer_id"]}, {"_id": 0}) or {}

    if request.method == "POST":
        inv_id = get_next_inv_id()
        doc = {
            "invoice_id":   inv_id,
            "so_id":        so_id,
            "customer_id":  so["customer_id"],
            "invoice_date": request.form.get("invoice_date") or datetime.utcnow().strftime("%Y-%m-%d"),
            "due_date":     request.form.get("due_date",""),
            "line_items":   so["line_items"],
            "subtotal":     so["subtotal"],
            "tax_type":     so["tax_type"],
            "tax_rate":     so["tax_rate"],
            "tax_amount":   so["tax_amount"],
            "gross_total":  so["gross_total"],
            "paid_amount":  0,
            "balance_due":  so["gross_total"],
            "status":       "UNPAID",
            "created_by":   session.get("username"),
            "created_at":   datetime.utcnow(),
        }
        sales_invoices_col.insert_one(doc)
        sales_orders_col.update_one({"so_id": so_id}, {"$set": {"status": "INVOICED"}})

        # Record GST transaction
        gst_transactions_col.insert_one({
            "type": "OUTPUT", "ref_id": inv_id, "ref_type": "sales_invoice",
            "customer_id": so["customer_id"], "gstin": customer.get("gstin",""),
            "tax_type": so["tax_type"], "tax_rate": so["tax_rate"],
            "taxable_amount": so["subtotal"], "tax_amount": so["tax_amount"],
            "date": datetime.utcnow(),
        })

        flash(f"Invoice {inv_id} created.", "success")
        return redirect(url_for("sales.view_invoice", invoice_id=inv_id))
    return render_template("sales/create_invoice.html", so=so, customer=customer)


@so_bp.route("/invoices/<invoice_id>")
@login_required
@permission_required("invoice.view")
def view_invoice(invoice_id):
    inv = sales_invoices_col.find_one({"invoice_id": invoice_id}, {"_id": 0})
    if not inv:
        flash("Invoice not found.", "danger")
        return redirect(url_for("sales.list_invoices"))
    customer = customers_col.find_one({"customer_id": inv["customer_id"]}, {"_id": 0}) or {}
    return render_template("sales/invoice_view.html", inv=inv, customer=customer)


@so_bp.route("/invoices/<invoice_id>/pay", methods=["POST"])
@login_required
@permission_required("ar.receive")
def receive_payment(invoice_id):
    inv = sales_invoices_col.find_one({"invoice_id": invoice_id})
    if not inv:
        flash("Invoice not found.", "danger")
        return redirect(url_for("sales.list_invoices"))
    amount = float(request.form.get("amount", 0) or 0)
    method = request.form.get("method", "Bank Transfer")
    new_paid = round(inv.get("paid_amount", 0) + amount, 2)
    balance  = round(inv["gross_total"] - new_paid, 2)
    status   = "PAID" if balance <= 0 else "PARTIAL"
    sales_invoices_col.update_one({"invoice_id": invoice_id}, {"$set": {
        "paid_amount": new_paid, "balance_due": max(balance, 0), "status": status,
        "last_payment_date": datetime.utcnow(), "last_payment_method": method,
    }})
    flash(f"Payment of ₹{amount:,.2f} recorded.", "success")
    return redirect(url_for("sales.view_invoice", invoice_id=invoice_id))


# ── Delivery Notes ────────────────────────────────────────────────

@so_bp.route("/deliveries/create/<so_id>", methods=["GET", "POST"])
@login_required
@permission_required("dn.create")
def create_delivery(so_id):
    so = sales_orders_col.find_one({"so_id": so_id}, {"_id": 0})
    if not so:
        flash("SO not found.", "danger")
        return redirect(url_for("sales.list_so"))
    if request.method == "POST":
        dn_id = get_next_dn_id()
        delivery_notes_col.insert_one({
            "dn_id":         dn_id,
            "so_id":         so_id,
            "customer_id":   so["customer_id"],
            "delivery_date": request.form.get("delivery_date") or datetime.utcnow().strftime("%Y-%m-%d"),
            "line_items":    so["line_items"],
            "notes":         request.form.get("notes",""),
            "status":        "DELIVERED",
            "created_by":    session.get("username"),
            "created_at":    datetime.utcnow(),
        })
        # Deduct stock for each line item
        for li in so.get("line_items", []):
            stock_col.update_one(
                {"product_id": li["product_id"]},
                {"$inc": {"quantity": -float(li["quantity"])}},
                upsert=True
            )
        flash(f"Delivery Note {dn_id} created and stock updated.", "success")
        return redirect(url_for("sales.view_so", so_id=so_id))
    return render_template("sales/create_delivery.html", so=so)
