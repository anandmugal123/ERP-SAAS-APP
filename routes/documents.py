"""
routes/documents.py
====================
Phase 1 — Document Completeness
  - Sales Invoice PDF download
  - Proforma Invoice / Quotation
  - Sales Return / Credit Note
  - Purchase Return / Debit Note
  - Email Invoice to Customer
  - Email PO to Supplier
"""

from flask import (Blueprint, request, redirect, url_for, flash,
                   render_template, session, jsonify, make_response)
from datetime import datetime, timedelta
from io import BytesIO
from auth import login_required, permission_required
from db import (db, get_next_sequence, sales_invoices_col, customers_col,
                purchase_orders_col, suppliers_col, stock_col,
                ap_invoices_col, products_col, sales_orders_col)
from mailer import send_email
import os

docs_bp = Blueprint("docs", __name__, url_prefix="/documents")

# Collections
credit_notes_col  = db["credit_notes"]
debit_notes_col   = db["debit_notes"]
proforma_col      = db["proforma_invoices"]
quotations_col    = db["quotations"]


# ── ID generators ─────────────────────────────────────────────────
def next_cn_id():   return f"CN{get_next_sequence('cn_id'):05d}"
def next_dn_id():   return f"DN{get_next_sequence('debit_note_id'):05d}"
def next_pf_id():   return f"PF{get_next_sequence('proforma_id'):05d}"
def next_quot_id(): return f"QT{get_next_sequence('quotation_id'):05d}"


# ═══════════════════════════════════════════════════════════════════
# SALES INVOICE PDF
# ═══════════════════════════════════════════════════════════════════

@docs_bp.route("/invoice/<invoice_id>/pdf")
@login_required
@permission_required("invoice.pdf")
def invoice_pdf(invoice_id):
    """Generate and stream Sales Invoice as PDF."""
    from utils.invoice_pdf import generate_invoice_pdf
    inv = sales_invoices_col.find_one({"invoice_id": invoice_id}, {"_id": 0})
    if not inv:
        flash("Invoice not found.", "danger")
        return redirect(url_for("sales.invoice_list"))
    cust = customers_col.find_one({"customer_id": inv.get("customer_id")}, {"_id": 0}) or {}
    company = db["company"].find_one({}, {"_id": 0}) or {}
    buf = generate_invoice_pdf(inv, cust, company)
    resp = make_response(buf.getvalue())
    resp.headers["Content-Type"] = "application/pdf"
    resp.headers["Content-Disposition"] = f'attachment; filename="{invoice_id}.pdf"'
    return resp


# ═══════════════════════════════════════════════════════════════════
# EMAIL INVOICE TO CUSTOMER
# ═══════════════════════════════════════════════════════════════════

@docs_bp.route("/invoice/<invoice_id>/email", methods=["POST"])
@login_required
@permission_required("invoice.create")
def email_invoice(invoice_id):
    """Email sales invoice PDF to customer."""
    from utils.invoice_pdf import generate_invoice_pdf
    inv  = sales_invoices_col.find_one({"invoice_id": invoice_id}, {"_id": 0})
    if not inv:
        return jsonify({"error": "Invoice not found"}), 404
    cust    = customers_col.find_one({"customer_id": inv.get("customer_id")}, {"_id": 0}) or {}
    company = db["company"].find_one({}, {"_id": 0}) or {}
    to_email = request.form.get("email") or cust.get("email", "")
    if not to_email:
        flash("No email address found for this customer.", "danger")
        return redirect(url_for("sales.view_invoice", invoice_id=invoice_id))
    buf = generate_invoice_pdf(inv, cust, company)
    subject = f"Invoice {invoice_id} from {company.get('name', 'ERP Suite')}"
    body = f"""<p>Dear {cust.get('name', 'Customer')},</p>
<p>Please find attached invoice <strong>{invoice_id}</strong> for ₹{inv.get('gross_total', 0):,.2f}.</p>
<p>Due date: {inv.get('due_date', 'As agreed')}</p>
<p>Thank you for your business.</p>
<p>Regards,<br>{company.get('name', '')}<br>{company.get('email', '')}<br>{company.get('phone', '')}</p>"""
    try:
        send_email(to_email, subject, body,
                   attachments=[{"filename": f"{invoice_id}.pdf",
                                 "data": buf.getvalue(),
                                 "mimetype": "application/pdf"}])
        sales_invoices_col.update_one(
            {"invoice_id": invoice_id},
            {"$set": {"emailed_at": datetime.utcnow(), "emailed_to": to_email}}
        )
        flash(f"Invoice emailed to {to_email}.", "success")
    except Exception as e:
        flash(f"Email failed: {e}", "danger")
    return redirect(url_for("sales.view_invoice", invoice_id=invoice_id))


# ═══════════════════════════════════════════════════════════════════
# EMAIL PO TO SUPPLIER
# ═══════════════════════════════════════════════════════════════════

@docs_bp.route("/po/<po_id>/email", methods=["POST"])
@login_required
@permission_required("po.pdf")
def email_po(po_id):
    """Email Purchase Order PDF to supplier."""
    from utils.po_pdf import generate_po_pdf
    po  = purchase_orders_col.find_one({"po_id": po_id}, {"_id": 0})
    if not po:
        return jsonify({"error": "PO not found"}), 404
    sup     = suppliers_col.find_one({"supplier_id": po.get("supplier_id")}, {"_id": 0}) or {}
    company = db["company"].find_one({}, {"_id": 0}) or {}
    to_email = request.form.get("email") or sup.get("email", "")
    if not to_email:
        flash("No email address found for this supplier.", "danger")
        return redirect(url_for("po.view_po", po_id=po_id))
    buf = generate_po_pdf(po, sup, company)
    subject = f"Purchase Order {po_id} from {company.get('name', 'ERP Suite')}"
    body = f"""<p>Dear {sup.get('name', 'Supplier')},</p>
<p>Please find attached Purchase Order <strong>{po_id}</strong> for ₹{po.get('gross_total', 0):,.2f}.</p>
<p>Delivery expected by: {po.get('delivery_date', 'As discussed')}</p>
<p>Please confirm receipt and expected delivery date.</p>
<p>Regards,<br>{company.get('name', '')}</p>"""
    try:
        send_email(to_email, subject, body,
                   attachments=[{"filename": f"{po_id}.pdf",
                                 "data": buf.getvalue(),
                                 "mimetype": "application/pdf"}])
        purchase_orders_col.update_one(
            {"po_id": po_id},
            {"$set": {"emailed_at": datetime.utcnow(), "emailed_to": to_email}}
        )
        flash(f"PO emailed to {to_email}.", "success")
    except Exception as e:
        flash(f"Email failed: {e}", "danger")
    return redirect(url_for("po.view_po", po_id=po_id))


# ═══════════════════════════════════════════════════════════════════
# PROFORMA INVOICE / QUOTATION
# ═══════════════════════════════════════════════════════════════════

@docs_bp.route("/proforma")
@login_required
@permission_required("invoice.view")
def proforma_list():
    items = list(proforma_col.find({}, {"_id": 0}).sort("created_at", -1).limit(100))
    custs = {c["customer_id"]: c for c in customers_col.find({}, {"_id": 0})}
    for i in items:
        i["customer_name"] = custs.get(i.get("customer_id"), {}).get("name", "—")
    return render_template("documents/proforma_list.html", items=items)


@docs_bp.route("/proforma/create", methods=["GET", "POST"])
@login_required
@permission_required("invoice.create")
def create_proforma():
    if request.method == "POST":
        f    = request.form
        cid  = f.get("customer_id", "")
        pfid = next_pf_id()
        items = _parse_line_items(f)
        sub   = sum(i["quantity"] * i["unit_price"] for i in items)
        ttype = f.get("tax_type", "IGST")
        trate = float(f.get("tax_rate", 18))
        tax   = round(sub * trate / 100, 2)
        valid_days = int(f.get("valid_days", 30))
        doc = {
            "proforma_id":  pfid,
            "customer_id":  cid,
            "date":         datetime.utcnow(),
            "valid_until":  datetime.utcnow() + timedelta(days=valid_days),
            "line_items":   items,
            "subtotal":     sub,
            "tax_type":     ttype,
            "tax_rate":     trate,
            "tax_amount":   tax,
            "gross_total":  sub + tax,
            "notes":        f.get("notes", ""),
            "status":       "OPEN",
            "created_by":   session.get("username"),
            "created_at":   datetime.utcnow(),
        }
        proforma_col.insert_one(doc)
        flash(f"Proforma Invoice {pfid} created.", "success")
        return redirect(url_for("docs.proforma_list"))
    customers = list(customers_col.find({}, {"_id": 0}).sort("name", 1))
    products  = list(products_col.find({}, {"_id": 0}).sort("name", 1))
    return render_template("documents/proforma_form.html",
                           customers=customers, products=products)


@docs_bp.route("/proforma/<pf_id>/convert-to-so", methods=["POST"])
@login_required
@permission_required("so.create")
def proforma_to_so(pf_id):
    """Convert proforma invoice to a Sales Order."""
    pf = proforma_col.find_one({"proforma_id": pf_id}, {"_id": 0})
    if not pf:
        flash("Proforma not found.", "danger")
        return redirect(url_for("docs.proforma_list"))
    from db import get_next_sequence
    so_id = f"SO{get_next_sequence('so_id'):05d}"
    so = {
        "so_id":        so_id,
        "customer_id":  pf["customer_id"],
        "line_items":   pf["line_items"],
        "subtotal":     pf["subtotal"],
        "tax_type":     pf["tax_type"],
        "tax_rate":     pf["tax_rate"],
        "tax_amount":   pf["tax_amount"],
        "gross_total":  pf["gross_total"],
        "status":       "CONFIRMED",
        "proforma_ref": pf_id,
        "created_by":   session.get("username"),
        "created_at":   datetime.utcnow(),
    }
    sales_orders_col.insert_one(so)
    proforma_col.update_one({"proforma_id": pf_id},
                            {"$set": {"status": "CONVERTED", "so_id": so_id}})
    flash(f"Converted to Sales Order {so_id}.", "success")
    return redirect(url_for("sales.view_so", so_id=so_id))


@docs_bp.route("/proforma/<pf_id>/pdf")
@login_required
@permission_required("invoice.pdf")
def proforma_pdf(pf_id):
    from utils.invoice_pdf import generate_proforma_pdf
    pf   = proforma_col.find_one({"proforma_id": pf_id}, {"_id": 0})
    cust = customers_col.find_one({"customer_id": pf.get("customer_id")}, {"_id": 0}) or {}
    company = db["company"].find_one({}, {"_id": 0}) or {}
    buf  = generate_proforma_pdf(pf, cust, company)
    resp = make_response(buf.getvalue())
    resp.headers["Content-Type"] = "application/pdf"
    resp.headers["Content-Disposition"] = f'attachment; filename="{pf_id}.pdf"'
    return resp


# ═══════════════════════════════════════════════════════════════════
# SALES RETURN / CREDIT NOTE
# ═══════════════════════════════════════════════════════════════════

@docs_bp.route("/credit-notes")
@login_required
@permission_required("invoice.view")
def credit_note_list():
    cns   = list(credit_notes_col.find({}, {"_id": 0}).sort("created_at", -1).limit(100))
    custs = {c["customer_id"]: c for c in customers_col.find({}, {"_id": 0})}
    for cn in cns:
        cn["customer_name"] = custs.get(cn.get("customer_id"), {}).get("name", "—")
    return render_template("documents/credit_note_list.html", cns=cns)


@docs_bp.route("/credit-notes/create", methods=["GET", "POST"])
@login_required
@permission_required("invoice.create")
def create_credit_note():
    if request.method == "POST":
        f      = request.form
        inv_id = f.get("invoice_id", "")
        inv    = sales_invoices_col.find_one({"invoice_id": inv_id}, {"_id": 0})
        if not inv:
            flash("Invoice not found.", "danger")
            return redirect(url_for("docs.create_credit_note"))
        cnid  = next_cn_id()
        items = _parse_line_items(f)
        sub   = sum(i["quantity"] * i["unit_price"] for i in items)
        ttype = inv.get("tax_type", "IGST")
        trate = float(inv.get("tax_rate", 18))
        tax   = round(sub * trate / 100, 2)
        reason = f.get("reason", "")
        # Stock return — add back to inventory
        restock = f.get("restock", "no") == "yes"
        if restock:
            for item in items:
                stock_col.update_one(
                    {"product_id": item["product_id"]},
                    {"$inc": {"quantity": item["quantity"]}},
                    upsert=True
                )
        cn = {
            "cn_id":        cnid,
            "invoice_id":   inv_id,
            "customer_id":  inv.get("customer_id"),
            "line_items":   items,
            "subtotal":     sub,
            "tax_type":     ttype,
            "tax_rate":     trate,
            "tax_amount":   tax,
            "gross_total":  sub + tax,
            "reason":       reason,
            "restocked":    restock,
            "status":       "ISSUED",
            "created_by":   session.get("username"),
            "created_at":   datetime.utcnow(),
        }
        credit_notes_col.insert_one(cn)
        # Reduce invoice balance
        sales_invoices_col.update_one(
            {"invoice_id": inv_id},
            {"$inc": {"balance_due": -(sub + tax)},
             "$push": {"credit_notes": cnid}}
        )
        # GST reversal
        db["gst_transactions"].insert_one({
            "type":          "OUTPUT_REVERSAL",
            "ref_id":        cnid,
            "ref_type":      "credit_note",
            "customer_id":   inv.get("customer_id"),
            "tax_type":      ttype,
            "tax_rate":      trate,
            "taxable_amount": sub,
            "tax_amount":    tax,
            "date":          datetime.utcnow(),
        })
        flash(f"Credit Note {cnid} issued. Invoice {inv_id} updated.", "success")
        return redirect(url_for("docs.credit_note_list"))
    invoices  = list(sales_invoices_col.find(
        {"status": {"$in": ["PAID", "PARTIAL", "UNPAID"]}},
        {"_id": 0}).sort("created_at", -1).limit(200))
    customers = list(customers_col.find({}, {"_id": 0}).sort("name", 1))
    products  = list(products_col.find({}, {"_id": 0}).sort("name", 1))
    return render_template("documents/credit_note_form.html",
                           invoices=invoices, customers=customers, products=products)


@docs_bp.route("/credit-notes/<cn_id>/pdf")
@login_required
@permission_required("invoice.pdf")
def credit_note_pdf(cn_id):
    from utils.invoice_pdf import generate_credit_note_pdf
    cn   = credit_notes_col.find_one({"cn_id": cn_id}, {"_id": 0})
    cust = customers_col.find_one({"customer_id": cn.get("customer_id")}, {"_id": 0}) or {}
    company = db["company"].find_one({}, {"_id": 0}) or {}
    buf  = generate_credit_note_pdf(cn, cust, company)
    resp = make_response(buf.getvalue())
    resp.headers["Content-Type"] = "application/pdf"
    resp.headers["Content-Disposition"] = f'attachment; filename="{cn_id}.pdf"'
    return resp


# ═══════════════════════════════════════════════════════════════════
# PURCHASE RETURN / DEBIT NOTE
# ═══════════════════════════════════════════════════════════════════

@docs_bp.route("/debit-notes")
@login_required
@permission_required("ap.view")
def debit_note_list():
    dns  = list(debit_notes_col.find({}, {"_id": 0}).sort("created_at", -1).limit(100))
    sups = {s["supplier_id"]: s for s in suppliers_col.find({}, {"_id": 0})}
    for dn in dns:
        dn["supplier_name"] = sups.get(dn.get("supplier_id"), {}).get("name", "—")
    return render_template("documents/debit_note_list.html", dns=dns)


@docs_bp.route("/debit-notes/create", methods=["GET", "POST"])
@login_required
@permission_required("ap.create")
def create_debit_note():
    if request.method == "POST":
        f      = request.form
        ap_id  = f.get("ap_invoice_id", "")
        ap_inv = ap_invoices_col.find_one({"ap_id": ap_id}, {"_id": 0})
        if not ap_inv:
            flash("AP Invoice not found.", "danger")
            return redirect(url_for("docs.create_debit_note"))
        dnid  = next_dn_id()
        items = _parse_line_items(f)
        sub   = sum(i["quantity"] * i["unit_price"] for i in items)
        ttype = ap_inv.get("tax_type", "IGST")
        trate = float(ap_inv.get("tax_rate", 18))
        tax   = round(sub * trate / 100, 2)
        reason = f.get("reason", "")
        # Remove returned goods from stock
        remove_stock = f.get("remove_stock", "no") == "yes"
        if remove_stock:
            for item in items:
                stock_col.update_one(
                    {"product_id": item["product_id"]},
                    {"$inc": {"quantity": -item["quantity"]}}
                )
        dn = {
            "dn_id":         dnid,
            "ap_invoice_id": ap_id,
            "supplier_id":   ap_inv.get("supplier_id"),
            "line_items":    items,
            "subtotal":      sub,
            "tax_type":      ttype,
            "tax_rate":      trate,
            "tax_amount":    tax,
            "gross_total":   sub + tax,
            "reason":        reason,
            "stock_removed": remove_stock,
            "status":        "ISSUED",
            "created_by":    session.get("username"),
            "created_at":    datetime.utcnow(),
        }
        debit_notes_col.insert_one(dn)
        # Reduce AP balance
        ap_invoices_col.update_one(
            {"ap_id": ap_id},
            {"$inc": {"balance_due": -(sub + tax)},
             "$push": {"debit_notes": dnid}}
        )
        # GST ITC reversal
        db["gst_transactions"].insert_one({
            "type":          "INPUT_REVERSAL",
            "ref_id":        dnid,
            "ref_type":      "debit_note",
            "supplier_id":   ap_inv.get("supplier_id"),
            "tax_type":      ttype,
            "tax_rate":      trate,
            "taxable_amount": sub,
            "tax_amount":    tax,
            "date":          datetime.utcnow(),
        })
        flash(f"Debit Note {dnid} issued. AP Invoice {ap_id} updated.", "success")
        return redirect(url_for("docs.debit_note_list"))
    ap_invoices = list(ap_invoices_col.find(
        {"status": {"$in": ["PAID", "PARTIAL", "UNPAID"]}},
        {"_id": 0}).sort("created_at", -1).limit(200))
    suppliers = list(suppliers_col.find({}, {"_id": 0}).sort("name", 1))
    products  = list(products_col.find({}, {"_id": 0}).sort("name", 1))
    return render_template("documents/debit_note_form.html",
                           ap_invoices=ap_invoices, suppliers=suppliers, products=products)


# ═══════════════════════════════════════════════════════════════════
# HELPERS
# ═══════════════════════════════════════════════════════════════════

def _parse_line_items(f):
    items = []
    product_ids = f.getlist("product_id[]")
    quantities  = f.getlist("quantity[]")
    unit_prices = f.getlist("unit_price[]")
    for pid, qty, up in zip(product_ids, quantities, unit_prices):
        if not pid or not qty: continue
        prod = products_col.find_one({"product_id": pid}, {"_id": 0}) or {}
        items.append({
            "product_id":   pid,
            "product_name": prod.get("name", pid),
            "quantity":     float(qty or 0),
            "unit_price":   float(up or 0),
            "uom":          prod.get("uom", "PCS"),
            "line_total":   float(qty or 0) * float(up or 0),
        })
    return items
