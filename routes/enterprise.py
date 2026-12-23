"""
routes/enterprise.py
====================
Enterprise-grade features — Phase 1 & 2:

Phase 1 — Document Completeness:
  - Sales Invoice PDF download
  - Sales Return / Credit Note
  - Purchase Return / Debit Note
  - Email invoice to customer
  - Proforma Invoice / Quotation

Phase 2 — Financial Controls:
  - Credit limit enforcement (checked on SO creation)
  - Budget management (dept-wise allocation + tracking)
  - Cost centre / profit centre on all transactions
  - Bank reconciliation
  - Payment terms overdue flagging
"""

from flask import (Blueprint, request, redirect, url_for, flash,
                   render_template, session, send_file, jsonify)
from datetime import datetime, timedelta
from auth import login_required, permission_required
from db import (db, get_next_sequence, company_col, customers_col,
                sales_invoices_col, purchase_orders_col,
                ap_invoices_col, suppliers_col, products_col,
                stock_col)
from mailer import send_email
import io

enterprise_bp = Blueprint("enterprise", __name__)

# ── New collections ────────────────────────────────────────────────
credit_notes_col   = db["credit_notes"]
debit_notes_col    = db["debit_notes"]
proforma_col       = db["proforma_invoices"]
budgets_col        = db["budgets"]
cost_centres_col   = db["cost_centres"]
bank_accounts_col  = db["bank_accounts"]
bank_txns_col      = db["bank_transactions"]
reconciliation_col = db["bank_reconciliation"]


# ══════════════════════════════════════════════════════════════════
# PHASE 1 — DOCUMENT COMPLETENESS
# ══════════════════════════════════════════════════════════════════

# ── Sales Invoice PDF ─────────────────────────────────────────────

@enterprise_bp.route("/sales/invoices/<invoice_id>/pdf")
@login_required
@permission_required("invoice.pdf")
def invoice_pdf(invoice_id):
    """Download Sales Invoice as PDF."""
    invoice  = sales_invoices_col.find_one({"invoice_id": invoice_id}, {"_id": 0})
    if not invoice:
        flash("Invoice not found.", "danger")
        return redirect(url_for("sales.invoice_list"))

    company  = company_col.find_one({}, {"_id": 0}) or {}
    customer = customers_col.find_one({"customer_id": invoice.get("customer_id")}, {"_id": 0}) or {}

    # Enrich line items with product names if missing
    line_items = invoice.get("line_items", [])
    for li in line_items:
        if not li.get("product_name"):
            p = products_col.find_one({"product_id": li.get("product_id")}, {"name": 1})
            li["product_name"] = p["name"] if p else li.get("product_id", "")

    invoice["line_items"] = line_items

    from utils.invoice_pdf import generate_invoice_pdf
    pdf_bytes = generate_invoice_pdf(invoice, company, customer)

    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=False,
        download_name=f"{invoice_id}.pdf",
    )


# ── Email Invoice to Customer ─────────────────────────────────────

@enterprise_bp.route("/sales/invoices/<invoice_id>/email", methods=["POST"])
@login_required
@permission_required("invoice.create")
def email_invoice(invoice_id):
    """Email invoice PDF to customer."""
    invoice  = sales_invoices_col.find_one({"invoice_id": invoice_id}, {"_id": 0})
    if not invoice:
        flash("Invoice not found.", "danger")
        return redirect(url_for("sales.invoice_list"))

    company  = company_col.find_one({}, {"_id": 0}) or {}
    customer = customers_col.find_one({"customer_id": invoice.get("customer_id")}, {"_id": 0}) or {}

    to_email = request.form.get("to_email") or customer.get("email", "")
    if not to_email:
        flash("No email address for this customer. Add one in the customer master.", "warning")
        return redirect(url_for("sales.view_invoice", invoice_id=invoice_id))

    # Generate PDF
    line_items = invoice.get("line_items", [])
    for li in line_items:
        if not li.get("product_name"):
            p = products_col.find_one({"product_id": li.get("product_id")}, {"name": 1})
            li["product_name"] = p["name"] if p else ""
    invoice["line_items"] = line_items

    from utils.invoice_pdf import generate_invoice_pdf
    pdf_bytes = generate_invoice_pdf(invoice, company, customer)

    gross    = invoice.get("gross_total", 0)
    due_date = invoice.get("due_date", "")
    co_name  = company.get("name", "ERP Suite")

    body_html = f"""
    <div style="font-family:Arial,sans-serif;max-width:600px;margin:0 auto">
      <div style="background:#1F4E79;color:white;padding:20px;text-align:center">
        <h2 style="margin:0">{co_name}</h2>
        <p style="margin:5px 0;opacity:.8">Tax Invoice</p>
      </div>
      <div style="padding:24px;background:#f9f9f9">
        <p>Dear {customer.get('name','Customer')},</p>
        <p>Please find your invoice <strong>{invoice_id}</strong> attached.</p>
        <table style="width:100%;border-collapse:collapse;margin:16px 0">
          <tr><td style="padding:8px;border-bottom:1px solid #eee;color:#666">Invoice No.</td>
              <td style="padding:8px;border-bottom:1px solid #eee;font-weight:bold">{invoice_id}</td></tr>
          <tr><td style="padding:8px;border-bottom:1px solid #eee;color:#666">Amount</td>
              <td style="padding:8px;border-bottom:1px solid #eee;font-weight:bold;color:#1F4E79">₹{gross:,.2f}</td></tr>
          <tr><td style="padding:8px;color:#666">Due Date</td>
              <td style="padding:8px;font-weight:bold">{due_date}</td></tr>
        </table>
        <p style="color:#666;font-size:13px">Please find the PDF attached. For any queries, 
        contact us at {company.get('email','')} or {company.get('phone','')}.</p>
      </div>
      <div style="padding:16px;background:#1F4E79;color:rgba(255,255,255,.7);font-size:12px;text-align:center">
        {co_name} &nbsp;|&nbsp; GSTIN: {company.get('gstin','')}
      </div>
    </div>"""

    try:
        send_email(
            to=to_email,
            subject=f"Invoice {invoice_id} from {co_name} — ₹{gross:,.2f}",
            body_html=body_html,
            attachments=[{
                "filename": f"{invoice_id}.pdf",
                "data": pdf_bytes,
                "mime": "application/pdf",
            }]
        )
        # Log it
        sales_invoices_col.update_one(
            {"invoice_id": invoice_id},
            {"$push": {"email_log": {
                "sent_to": to_email,
                "sent_by": session.get("username"),
                "sent_at": datetime.utcnow(),
            }}}
        )
        flash(f"Invoice emailed to {to_email}.", "success")
    except Exception as e:
        flash(f"Email failed: {str(e)}", "danger")

    return redirect(url_for("sales.view_invoice", invoice_id=invoice_id))


# ── Proforma Invoice / Quotation ─────────────────────────────────

@enterprise_bp.route("/proforma")
@login_required
@permission_required("invoice.view")
def proforma_list():
    items = list(proforma_col.find({}, {"_id": 0}).sort("created_at", -1))
    return render_template("enterprise/proforma_list.html", items=items)


@enterprise_bp.route("/proforma/create", methods=["GET", "POST"])
@login_required
@permission_required("invoice.create")
def create_proforma():
    customers = list(customers_col.find({}, {"_id": 0}).sort("name", 1))
    products  = list(products_col.find({}, {"_id": 0}).sort("name", 1))

    if request.method == "POST":
        f         = request.form
        pf_id     = f"PF{get_next_sequence('proforma_id'):05d}"
        customer_id = f.get("customer_id", "")
        customer    = customers_col.find_one({"customer_id": customer_id}, {"_id": 0}) or {}

        line_items = _parse_line_items(f)
        subtotal   = sum(li["line_total"] for li in line_items)
        tax_type   = f.get("tax_type", "IGST")
        tax_rate   = float(f.get("tax_rate", 18))
        tax_amount = subtotal * tax_rate / 100
        gross      = subtotal + tax_amount

        doc = {
            "proforma_id":   pf_id,
            "customer_id":   customer_id,
            "customer_name": customer.get("name", ""),
            "valid_till":    f.get("valid_till", ""),
            "line_items":    line_items,
            "tax_type":      tax_type,
            "tax_rate":      tax_rate,
            "subtotal":      subtotal,
            "tax_amount":    tax_amount,
            "gross_total":   gross,
            "notes":         f.get("notes", ""),
            "status":        "OPEN",   # OPEN / CONVERTED / CANCELLED
            "created_by":    session.get("username"),
            "created_at":    datetime.utcnow(),
        }
        proforma_col.insert_one(doc)
        flash(f"Proforma Invoice {pf_id} created.", "success")
        return redirect(url_for("enterprise.proforma_list"))

    return render_template("enterprise/proforma_form.html",
                           customers=customers, products=products)


@enterprise_bp.route("/proforma/<pf_id>/convert", methods=["POST"])
@login_required
@permission_required("so.create")
def convert_proforma_to_so(pf_id):
    """Convert a proforma invoice to a Sales Order."""
    pf = proforma_col.find_one({"proforma_id": pf_id}, {"_id": 0})
    if not pf:
        flash("Proforma not found.", "danger")
        return redirect(url_for("enterprise.proforma_list"))

    so_id = f"SO{get_next_sequence('so_id'):05d}"
    from db import sales_orders_col
    sales_orders_col.insert_one({
        "so_id":         so_id,
        "customer_id":   pf["customer_id"],
        "customer_name": pf.get("customer_name", ""),
        "line_items":    pf["line_items"],
        "tax_type":      pf["tax_type"],
        "tax_rate":      pf["tax_rate"],
        "subtotal":      pf["subtotal"],
        "tax_amount":    pf["tax_amount"],
        "gross_total":   pf["gross_total"],
        "status":        "CONFIRMED",
        "source":        "proforma",
        "proforma_id":   pf_id,
        "created_by":    session.get("username"),
        "created_at":    datetime.utcnow(),
    })
    proforma_col.update_one(
        {"proforma_id": pf_id},
        {"$set": {"status": "CONVERTED", "converted_so": so_id}}
    )
    flash(f"Proforma {pf_id} converted to Sales Order {so_id}.", "success")
    return redirect(url_for("sales.view_so", so_id=so_id))


@enterprise_bp.route("/proforma/<pf_id>/pdf")
@login_required
@permission_required("invoice.pdf")
def proforma_pdf(pf_id):
    """Download proforma as PDF."""
    pf = proforma_col.find_one({"proforma_id": pf_id}, {"_id": 0})
    if not pf:
        flash("Not found.", "danger")
        return redirect(url_for("enterprise.proforma_list"))

    company  = company_col.find_one({}, {"_id": 0}) or {}
    customer = customers_col.find_one({"customer_id": pf.get("customer_id")}, {"_id": 0}) or {}
    pf["invoice_id"] = pf_id
    pf["status"]     = "PROFORMA"
    pf["invoice_date"] = pf.get("created_at")
    pf["due_date"]   = pf.get("valid_till", "")

    from utils.invoice_pdf import generate_invoice_pdf
    pdf_bytes = generate_invoice_pdf(pf, company, customer)
    return send_file(io.BytesIO(pdf_bytes), mimetype="application/pdf",
                     download_name=f"{pf_id}.pdf")


# ── Sales Return / Credit Note ────────────────────────────────────

@enterprise_bp.route("/credit-notes")
@login_required
@permission_required("invoice.view")
def credit_note_list():
    notes = list(credit_notes_col.find({}, {"_id": 0}).sort("created_at", -1))
    return render_template("enterprise/credit_note_list.html", notes=notes)


@enterprise_bp.route("/credit-notes/create", methods=["GET", "POST"])
@login_required
@permission_required("invoice.create")
def create_credit_note():
    invoices  = list(sales_invoices_col.find(
        {"status": {"$in": ["PAID", "PARTIAL", "UNPAID"]}},
        {"_id": 0, "invoice_id": 1, "customer_id": 1, "gross_total": 1}
    ).sort("created_at", -1))
    customers = list(customers_col.find({}, {"_id": 0}).sort("name", 1))

    if request.method == "POST":
        f           = request.form
        cn_id       = f"CN{get_next_sequence('cn_id'):05d}"
        invoice_id  = f.get("invoice_id", "")
        invoice     = sales_invoices_col.find_one({"invoice_id": invoice_id}, {"_id": 0}) or {}
        customer_id = f.get("customer_id") or invoice.get("customer_id", "")
        customer    = customers_col.find_one({"customer_id": customer_id}, {"_id": 0}) or {}

        line_items  = _parse_line_items(f)
        subtotal    = sum(li["line_total"] for li in line_items)
        tax_rate    = float(f.get("tax_rate", invoice.get("tax_rate", 18)))
        tax_type    = f.get("tax_type", invoice.get("tax_type", "IGST"))
        tax_amount  = subtotal * tax_rate / 100
        gross       = subtotal + tax_amount
        reason      = f.get("reason", "")

        doc = {
            "cn_id":         cn_id,
            "invoice_id":    invoice_id,
            "customer_id":   customer_id,
            "customer_name": customer.get("name", ""),
            "reason":        reason,
            "line_items":    line_items,
            "tax_type":      tax_type,
            "tax_rate":      tax_rate,
            "subtotal":      subtotal,
            "tax_amount":    tax_amount,
            "gross_total":   gross,
            "status":        "ISSUED",
            "created_by":    session.get("username"),
            "created_at":    datetime.utcnow(),
        }
        credit_notes_col.insert_one(doc)

        # Return goods to stock
        for li in line_items:
            if li.get("product_id"):
                stock_col.update_one(
                    {"product_id": li["product_id"]},
                    {"$inc": {"quantity": li.get("quantity", 0)}},
                    upsert=True
                )

        # Reduce invoice balance if linked
        if invoice_id:
            sales_invoices_col.update_one(
                {"invoice_id": invoice_id},
                {"$inc": {"balance_due": -gross},
                 "$push": {"credit_notes": cn_id}}
            )

        flash(f"Credit Note {cn_id} issued. Stock updated.", "success")
        return redirect(url_for("enterprise.credit_note_list"))

    return render_template("enterprise/credit_note_form.html",
                           invoices=invoices, customers=customers,
                           products=list(products_col.find({}, {"_id": 0}).sort("name", 1)))


# ── Purchase Return / Debit Note ──────────────────────────────────

@enterprise_bp.route("/debit-notes")
@login_required
@permission_required("ap.view")
def debit_note_list():
    notes = list(debit_notes_col.find({}, {"_id": 0}).sort("created_at", -1))
    return render_template("enterprise/debit_note_list.html", notes=notes)


@enterprise_bp.route("/debit-notes/create", methods=["GET", "POST"])
@login_required
@permission_required("ap.create")
def create_debit_note():
    ap_invs   = list(ap_invoices_col.find(
        {}, {"_id": 0, "ap_id": 1, "supplier_id": 1, "gross_total": 1}
    ).sort("created_at", -1))
    suppliers = list(suppliers_col.find({}, {"_id": 0}).sort("name", 1))

    if request.method == "POST":
        f           = request.form
        dn_id       = f"DN{get_next_sequence('dn_id'):05d}"
        ap_id       = f.get("ap_id", "")
        ap_inv      = ap_invoices_col.find_one({"ap_id": ap_id}, {"_id": 0}) or {}
        supplier_id = f.get("supplier_id") or ap_inv.get("supplier_id", "")
        supplier    = suppliers_col.find_one({"supplier_id": supplier_id}, {"_id": 0}) or {}

        line_items  = _parse_line_items(f)
        subtotal    = sum(li["line_total"] for li in line_items)
        tax_rate    = float(f.get("tax_rate", ap_inv.get("tax_rate", 18)))
        tax_type    = f.get("tax_type", ap_inv.get("tax_type", "IGST"))
        tax_amount  = subtotal * tax_rate / 100
        gross       = subtotal + tax_amount
        reason      = f.get("reason", "")

        doc = {
            "dn_id":          dn_id,
            "ap_id":          ap_id,
            "supplier_id":    supplier_id,
            "supplier_name":  supplier.get("name", ""),
            "reason":         reason,
            "line_items":     line_items,
            "tax_type":       tax_type,
            "tax_rate":       tax_rate,
            "subtotal":       subtotal,
            "tax_amount":     tax_amount,
            "gross_total":    gross,
            "status":         "ISSUED",
            "created_by":     session.get("username"),
            "created_at":     datetime.utcnow(),
        }
        debit_notes_col.insert_one(doc)

        # Remove goods from stock (returned to supplier)
        for li in line_items:
            if li.get("product_id"):
                stock_col.update_one(
                    {"product_id": li["product_id"]},
                    {"$inc": {"quantity": -li.get("quantity", 0)}}
                )

        # Reduce AP balance
        if ap_id:
            ap_invoices_col.update_one(
                {"ap_id": ap_id},
                {"$inc": {"balance_due": -gross},
                 "$push": {"debit_notes": dn_id}}
            )

        flash(f"Debit Note {dn_id} issued. Stock reduced.", "success")
        return redirect(url_for("enterprise.debit_note_list"))

    return render_template("enterprise/debit_note_form.html",
                           ap_invs=ap_invs, suppliers=suppliers,
                           products=list(products_col.find({}, {"_id": 0}).sort("name", 1)))


# ══════════════════════════════════════════════════════════════════
# PHASE 2 — FINANCIAL CONTROLS
# ══════════════════════════════════════════════════════════════════

# ── Budget Management ─────────────────────────────────────────────

@enterprise_bp.route("/budgets")
@login_required
@permission_required("gl.view")
def budget_list():
    budgets = list(budgets_col.find({}, {"_id": 0}).sort("year", -1))
    return render_template("enterprise/budget_list.html", budgets=budgets)


@enterprise_bp.route("/budgets/create", methods=["GET", "POST"])
@login_required
@permission_required("gl.post")
def create_budget():
    cost_centres = list(cost_centres_col.find({}, {"_id": 0}).sort("name", 1))

    if request.method == "POST":
        f          = request.form
        budget_id  = f"BUD{get_next_sequence('budget_id'):05d}"
        year       = int(f.get("year", datetime.utcnow().year))
        dept       = f.get("department", "")
        cc_id      = f.get("cost_centre_id", "")

        # Monthly allocations
        months = ["jan","feb","mar","apr","may","jun",
                  "jul","aug","sep","oct","nov","dec"]
        monthly = {m: float(f.get(f"budget_{m}", 0)) for m in months}
        total   = sum(monthly.values())

        doc = {
            "budget_id":       budget_id,
            "year":            year,
            "department":      dept,
            "cost_centre_id":  cc_id,
            "category":        f.get("category", "expense"),
            "monthly":         monthly,
            "total_budget":    total,
            "total_spent":     0,
            "status":          "ACTIVE",
            "notes":           f.get("notes", ""),
            "created_by":      session.get("username"),
            "created_at":      datetime.utcnow(),
        }
        budgets_col.insert_one(doc)
        flash(f"Budget {budget_id} created for {dept} — FY {year}.", "success")
        return redirect(url_for("enterprise.budget_list"))

    return render_template("enterprise/budget_form.html",
                           cost_centres=cost_centres,
                           current_year=datetime.utcnow().year)


@enterprise_bp.route("/budgets/<budget_id>")
@login_required
@permission_required("gl.view")
def budget_detail(budget_id):
    budget = budgets_col.find_one({"budget_id": budget_id}, {"_id": 0})
    if not budget:
        flash("Budget not found.", "danger")
        return redirect(url_for("enterprise.budget_list"))
    return render_template("enterprise/budget_detail.html", budget=budget)


# ── Cost Centres ──────────────────────────────────────────────────

@enterprise_bp.route("/cost-centres")
@login_required
@permission_required("gl.view")
def cost_centre_list():
    centres = list(cost_centres_col.find({}, {"_id": 0}).sort("name", 1))
    return render_template("enterprise/cost_centre_list.html", centres=centres)


@enterprise_bp.route("/cost-centres/create", methods=["GET", "POST"])
@login_required
@permission_required("gl.post")
def create_cost_centre():
    if request.method == "POST":
        f     = request.form
        cc_id = f"CC{get_next_sequence('cc_id'):05d}"
        doc   = {
            "cc_id":       cc_id,
            "name":        f.get("name", ""),
            "type":        f.get("type", "cost"),   # cost / profit
            "department":  f.get("department", ""),
            "manager":     f.get("manager", ""),
            "description": f.get("description", ""),
            "is_active":   True,
            "created_by":  session.get("username"),
            "created_at":  datetime.utcnow(),
        }
        cost_centres_col.insert_one(doc)
        flash(f"Cost Centre {cc_id} — {doc['name']} created.", "success")
        return redirect(url_for("enterprise.cost_centre_list"))
    return render_template("enterprise/cost_centre_form.html")


# ── Bank Accounts ─────────────────────────────────────────────────

@enterprise_bp.route("/bank-accounts")
@login_required
@permission_required("gl.view")
def bank_account_list():
    accounts = list(bank_accounts_col.find({}, {"_id": 0}).sort("bank_name", 1))
    return render_template("enterprise/bank_account_list.html", accounts=accounts)


@enterprise_bp.route("/bank-accounts/create", methods=["GET", "POST"])
@login_required
@permission_required("gl.post")
def create_bank_account():
    if request.method == "POST":
        f      = request.form
        ba_id  = f"BA{get_next_sequence('ba_id'):05d}"
        doc    = {
            "ba_id":          ba_id,
            "bank_name":      f.get("bank_name", ""),
            "account_no":     f.get("account_no", ""),
            "ifsc":           f.get("ifsc", ""),
            "account_type":   f.get("account_type", "Current"),
            "branch":         f.get("branch", ""),
            "opening_balance":float(f.get("opening_balance", 0)),
            "current_balance":float(f.get("opening_balance", 0)),
            "currency":       f.get("currency", "INR"),
            "is_active":      True,
            "created_at":     datetime.utcnow(),
        }
        bank_accounts_col.insert_one(doc)
        flash(f"Bank Account {ba_id} added.", "success")
        return redirect(url_for("enterprise.bank_account_list"))
    return render_template("enterprise/bank_account_form.html")


# ── Bank Reconciliation ───────────────────────────────────────────

@enterprise_bp.route("/bank-reconciliation")
@login_required
@permission_required("gl.view")
def bank_reconciliation():
    accounts = list(bank_accounts_col.find({"is_active": True}, {"_id": 0}))
    selected_ba = request.args.get("ba_id", "")
    txns = []
    account = {}
    if selected_ba:
        account = bank_accounts_col.find_one({"ba_id": selected_ba}, {"_id": 0}) or {}
        txns    = list(bank_txns_col.find(
            {"ba_id": selected_ba},
            {"_id": 0}
        ).sort("date", -1).limit(100))

    return render_template("enterprise/bank_reconciliation.html",
                           accounts=accounts, selected_ba=selected_ba,
                           account=account, txns=txns)


@enterprise_bp.route("/bank-reconciliation/import", methods=["POST"])
@login_required
@permission_required("gl.post")
def import_bank_statement():
    """Import bank statement entries manually."""
    f     = request.form
    ba_id = f.get("ba_id", "")
    date  = f.get("date", "")
    desc  = f.get("description", "")
    debit = float(f.get("debit", 0) or 0)
    credit= float(f.get("credit", 0) or 0)
    ref   = f.get("reference", "")

    txn = {
        "ba_id":       ba_id,
        "date":        date,
        "description": desc,
        "debit":       debit,
        "credit":      credit,
        "reference":   ref,
        "reconciled":  False,
        "created_at":  datetime.utcnow(),
    }
    bank_txns_col.insert_one(txn)

    # Update bank account balance
    net = credit - debit
    bank_accounts_col.update_one(
        {"ba_id": ba_id},
        {"$inc": {"current_balance": net}}
    )

    flash("Bank transaction recorded.", "success")
    return redirect(url_for("enterprise.bank_reconciliation", ba_id=ba_id))


@enterprise_bp.route("/bank-reconciliation/reconcile", methods=["POST"])
@login_required
@permission_required("gl.post")
def mark_reconciled():
    txn_id = request.form.get("txn_id")
    from bson import ObjectId
    bank_txns_col.update_one(
        {"_id": ObjectId(txn_id)},
        {"$set": {"reconciled": True, "reconciled_by": session.get("username"),
                  "reconciled_at": datetime.utcnow()}}
    )
    ba_id = request.form.get("ba_id", "")
    flash("Transaction marked as reconciled.", "success")
    return redirect(url_for("enterprise.bank_reconciliation", ba_id=ba_id))


# ── Credit Limit Check (API used by SO creation) ──────────────────

@enterprise_bp.route("/api/credit-limit-check")
@login_required
def credit_limit_check():
    customer_id  = request.args.get("customer_id", "")
    amount       = float(request.args.get("amount", 0))
    customer     = customers_col.find_one({"customer_id": customer_id}, {"_id": 0})
    if not customer:
        return jsonify({"ok": True, "message": ""})

    limit = float(customer.get("credit_limit", 0))
    if limit <= 0:
        return jsonify({"ok": True, "message": ""})

    # Sum outstanding invoices
    from db import sales_invoices_col as si
    outstanding = list(si.aggregate([
        {"$match": {"customer_id": customer_id, "status": {"$ne": "PAID"}}},
        {"$group": {"_id": None, "total": {"$sum": "$balance_due"}}}
    ]))
    outstanding_amt = outstanding[0]["total"] if outstanding else 0
    available = limit - outstanding_amt

    if outstanding_amt + amount > limit:
        return jsonify({
            "ok": False,
            "message": f"Credit limit exceeded. Limit: ₹{limit:,.0f} | Outstanding: ₹{outstanding_amt:,.0f} | Available: ₹{available:,.0f}",
            "limit": limit,
            "outstanding": outstanding_amt,
            "available": available,
        })
    return jsonify({
        "ok": True,
        "message": f"Credit OK. Available: ₹{available:,.0f}",
        "available": available,
    })


# ── Overdue Invoice Dashboard ─────────────────────────────────────

@enterprise_bp.route("/overdue")
@login_required
@permission_required("ar.view")
def overdue_dashboard():
    from db import sales_invoices_col as si
    today = datetime.utcnow().date()

    # Find all unpaid/partial invoices with due dates
    unpaid = list(si.find(
        {"status": {"$in": ["UNPAID", "PARTIAL"]}},
        {"_id": 0}
    ))

    overdue = []
    for inv in unpaid:
        due = inv.get("due_date")
        if not due:
            continue
        if isinstance(due, str):
            try:
                due = datetime.strptime(due, "%Y-%m-%d").date()
            except Exception:
                continue
        elif hasattr(due, "date"):
            due = due.date()

        days_overdue = (today - due).days
        if days_overdue > 0:
            customer = customers_col.find_one(
                {"customer_id": inv.get("customer_id")}, {"name": 1, "_id": 0}
            ) or {}
            inv["days_overdue"]   = days_overdue
            inv["customer_name"]  = customer.get("name", inv.get("customer_id"))
            inv["bucket"] = (
                "1-30"  if days_overdue <= 30 else
                "31-60" if days_overdue <= 60 else
                "61-90" if days_overdue <= 90 else "90+"
            )
            overdue.append(inv)

    overdue.sort(key=lambda x: x["days_overdue"], reverse=True)

    buckets = {"1-30": 0, "31-60": 0, "61-90": 0, "90+": 0}
    for inv in overdue:
        buckets[inv["bucket"]] = buckets.get(inv["bucket"], 0) + inv.get("balance_due", 0)

    return render_template("enterprise/overdue_dashboard.html",
                           overdue=overdue, buckets=buckets,
                           total_overdue=sum(inv.get("balance_due", 0) for inv in overdue))


# ── Helpers ───────────────────────────────────────────────────────

def _parse_line_items(f) -> list:
    """Parse line items from a multi-row form POST."""
    items  = []
    p_ids  = f.getlist("product_id[]")
    p_names= f.getlist("product_name[]")
    qtys   = f.getlist("quantity[]")
    prices = f.getlist("unit_price[]")
    uoms   = f.getlist("uom[]")
    hsns   = f.getlist("hsn_sac[]")

    for i, pid in enumerate(p_ids):
        try:
            qty   = float(qtys[i]) if i < len(qtys) else 0
            price = float(prices[i]) if i < len(prices) else 0
        except (ValueError, IndexError):
            continue
        if qty <= 0:
            continue

        prod = products_col.find_one({"product_id": pid}, {"_id": 0}) if pid else {}

        items.append({
            "product_id":   pid,
            "product_name": (p_names[i] if i < len(p_names) else "") or (prod.get("name", "") if prod else ""),
            "hsn_sac":      (hsns[i] if i < len(hsns) else "") or (prod.get("hsn_sac", "") if prod else ""),
            "quantity":     qty,
            "uom":          (uoms[i] if i < len(uoms) else "") or (prod.get("uom", "PCS") if prod else "PCS"),
            "unit_price":   price,
            "line_total":   qty * price,
        })
    return items
