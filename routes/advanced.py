"""
routes/advanced.py
==================
Phase 5 — Analytics & Reporting:
  Balance Sheet, Cash Flow Statement, Custom Reports, Charts API

Phase 6 — Operations & Integration:
  Multi-currency, Vendor Portal, Customer Portal, Tally Export

Phase 7 — Manufacturing:
  Bill of Materials, Production Orders, WIP tracking

Phase 8 — Infrastructure:
  Audit Log Viewer, System Health, Data Export, Background Jobs
"""

from flask import (Blueprint, request, redirect, url_for, flash,
                   render_template, session, jsonify, send_file,
                   Response)
from datetime import datetime, timedelta
from auth import login_required, permission_required, admin_required
from db import (db, company_col, gl_entries_col, chart_of_accounts_col,
                purchase_orders_col, sales_invoices_col, ap_invoices_col,
                customers_col, suppliers_col, products_col, stock_col,
                employees_col, payroll_col, gst_transactions_col)
import io, json, csv

advanced_bp = Blueprint("advanced", __name__)

# ── New collections ───────────────────────────────────────────────
currencies_col   = db["currencies"]
forex_col        = db["forex_rates"]
bom_col          = db["bill_of_materials"]
production_col   = db["production_orders"]
wip_col          = db["work_in_progress"]
quality_col      = db["quality_checks"]
audit_log_col    = db["audit_log"]
system_log_col   = db["security_log"]


# ══════════════════════════════════════════════════════════════════
# PHASE 5 — ANALYTICS & FINANCIAL STATEMENTS
# ══════════════════════════════════════════════════════════════════

@advanced_bp.route("/reports/balance-sheet")
@login_required
@permission_required("gl.view")
def balance_sheet():
    """Generate Balance Sheet from GL entries."""
    as_of = request.args.get("as_of", datetime.utcnow().strftime("%Y-%m-%d"))

    # Get all COA accounts
    accounts = list(chart_of_accounts_col.find({}, {"_id": 0}))
    acc_map  = {a["code"]: a for a in accounts}

    # Aggregate GL balances per account (all entries up to as_of date)
    try:
        as_of_dt = datetime.strptime(as_of, "%Y-%m-%d")
    except Exception:
        as_of_dt = datetime.utcnow()

    pipeline = [
        {"$match": {"date": {"$lte": as_of_dt}}},
        {"$group": {
            "_id": "$debit_account",
            "total_debit": {"$sum": "$amount"}
        }}
    ]
    debits = {r["_id"]: r["total_debit"] for r in gl_entries_col.aggregate(pipeline)}

    pipeline2 = [
        {"$match": {"date": {"$lte": as_of_dt}}},
        {"$group": {
            "_id": "$credit_account",
            "total_credit": {"$sum": "$amount"}
        }}
    ]
    credits = {r["_id"]: r["total_credit"] for r in gl_entries_col.aggregate(pipeline2)}

    # Compute net balance per account
    all_codes = set(list(debits.keys()) + list(credits.keys()))
    balances  = {}
    for code in all_codes:
        acc = acc_map.get(code, {})
        d   = debits.get(code, 0)
        c   = credits.get(code, 0)
        acc_type = acc.get("type", "")
        # Assets & Expenses: Dr balance = positive
        # Liabilities, Equity, Income: Cr balance = positive
        if acc_type in ("Asset", "Expense"):
            balances[code] = {"acc": acc, "balance": d - c}
        else:
            balances[code] = {"acc": acc, "balance": c - d}

    # Group into BS sections
    assets      = {k: v for k, v in balances.items() if v["acc"].get("type") == "Asset"}
    liabilities = {k: v for k, v in balances.items() if v["acc"].get("type") == "Liability"}
    equity      = {k: v for k, v in balances.items() if v["acc"].get("type") == "Equity"}

    total_assets = sum(v["balance"] for v in assets.values())
    total_liab   = sum(v["balance"] for v in liabilities.values())
    total_equity = sum(v["balance"] for v in equity.values())
    total_le     = total_liab + total_equity

    company = company_col.find_one({}, {"_id": 0}) or {}

    return render_template("reports/balance_sheet.html",
                           as_of=as_of, company=company,
                           assets=assets, liabilities=liabilities, equity=equity,
                           total_assets=total_assets, total_liab=total_liab,
                           total_equity=total_equity, total_le=total_le,
                           balanced=(abs(total_assets - total_le) < 0.01))


@advanced_bp.route("/reports/cash-flow")
@login_required
@permission_required("gl.view")
def cash_flow():
    """Cash Flow Statement (indirect method) from GL data."""
    period = request.args.get("period", datetime.utcnow().strftime("%Y-%m"))
    try:
        y, m = int(period[:4]), int(period[5:7])
        start = datetime(y, m, 1)
        end   = datetime(y, m+1, 1) if m < 12 else datetime(y+1, 1, 1)
    except Exception:
        start = datetime.utcnow().replace(day=1)
        end   = datetime.utcnow()

    # Operating activities — from AP payments and AR receipts
    ar_pipeline = [
        {"$match": {"created_at": {"$gte": start, "$lt": end}, "status": "PAID"}},
        {"$group": {"_id": None, "total": {"$sum": "$gross_total"}}}
    ]
    ar_received = (list(sales_invoices_col.aggregate(ar_pipeline)) or [{"total": 0}])[0]["total"]

    ap_pipeline = [
        {"$match": {"created_at": {"$gte": start, "$lt": end}, "status": "PAID"}},
        {"$group": {"_id": None, "total": {"$sum": "$gross_total"}}}
    ]
    ap_paid = (list(ap_invoices_col.aggregate(ap_pipeline)) or [{"total": 0}])[0]["total"]

    # Payroll
    payroll_pipeline = [
        {"$match": {"month": period}},
        {"$group": {"_id": None, "total": {"$sum": "$net_salary"}}}
    ]
    payroll_paid = (list(payroll_col.aggregate(payroll_pipeline)) or [{"total": 0}])[0]["total"]

    operating_inflow  = ar_received
    operating_outflow = ap_paid + payroll_paid
    net_operating     = operating_inflow - operating_outflow

    # Investing activities — fixed asset purchases (from GL)
    investing_outflow = 0
    investing_inflow  = 0
    net_investing     = investing_inflow - investing_outflow

    # Financing activities
    net_financing = 0

    net_change  = net_operating + net_investing + net_financing
    company     = company_col.find_one({}, {"_id": 0}) or {}

    return render_template("reports/cash_flow.html",
                           period=period, company=company,
                           ar_received=ar_received,
                           ap_paid=ap_paid,
                           payroll_paid=payroll_paid,
                           operating_inflow=operating_inflow,
                           operating_outflow=operating_outflow,
                           net_operating=net_operating,
                           investing_inflow=investing_inflow,
                           investing_outflow=investing_outflow,
                           net_investing=net_investing,
                           net_financing=net_financing,
                           net_change=net_change)


@advanced_bp.route("/api/dashboard/charts")
@login_required
def dashboard_charts():
    """JSON API for dashboard charts."""
    # Last 6 months of sales
    today = datetime.utcnow()
    months_data = []
    for i in range(5, -1, -1):
        dt    = datetime(today.year, today.month, 1) - timedelta(days=30*i)
        label = dt.strftime("%b %Y")
        mo    = dt.strftime("%Y-%m")
        s_start = datetime(dt.year, dt.month, 1)
        s_end   = datetime(dt.year, dt.month+1, 1) if dt.month < 12 else datetime(dt.year+1, 1, 1)

        sales = list(sales_invoices_col.aggregate([
            {"$match": {"created_at": {"$gte": s_start, "$lt": s_end}}},
            {"$group": {"_id": None, "total": {"$sum": "$gross_total"}}}
        ]))
        purchases = list(ap_invoices_col.aggregate([
            {"$match": {"created_at": {"$gte": s_start, "$lt": s_end}}},
            {"$group": {"_id": None, "total": {"$sum": "$gross_total"}}}
        ]))

        months_data.append({
            "label":    label,
            "sales":    round(sales[0]["total"] if sales else 0, 2),
            "purchases":round(purchases[0]["total"] if purchases else 0, 2),
        })

    # Top 5 customers by revenue
    top_customers = list(sales_invoices_col.aggregate([
        {"$group": {"_id": "$customer_id", "total": {"$sum": "$gross_total"}}},
        {"$sort": {"total": -1}},
        {"$limit": 5}
    ]))
    for c in top_customers:
        cust = customers_col.find_one({"customer_id": c["_id"]}, {"name": 1, "_id": 0}) or {}
        c["name"] = cust.get("name", c["_id"])
        c["total"] = round(c["total"], 2)

    # Stock value by category
    stock_by_cat = list(stock_col.aggregate([
        {"$lookup": {"from": "products", "localField": "product_id",
                     "foreignField": "product_id", "as": "product"}},
        {"$unwind": {"path": "$product", "preserveNullAndEmptyArrays": True}},
        {"$group": {
            "_id":   {"$ifNull": ["$product.category", "Uncategorized"]},
            "value": {"$sum": {"$multiply": ["$quantity", {"$ifNull": ["$product.unit_price", 0]}]}}
        }},
        {"$sort": {"value": -1}},
        {"$limit": 8}
    ]))

    return jsonify({
        "monthly_trend":  months_data,
        "top_customers":  top_customers,
        "stock_by_category": [{"category": r["_id"], "value": round(r["value"], 2)}
                               for r in stock_by_cat],
    })


@advanced_bp.route("/reports/custom")
@login_required
@permission_required("reports.view")
def custom_report():
    """Custom report builder."""
    report_type = request.args.get("type", "sales")
    from_date   = request.args.get("from", (datetime.utcnow() - timedelta(days=30)).strftime("%Y-%m-%d"))
    to_date     = request.args.get("to",   datetime.utcnow().strftime("%Y-%m-%d"))
    group_by    = request.args.get("group", "month")
    fmt         = request.args.get("format", "html")

    try:
        start = datetime.strptime(from_date, "%Y-%m-%d")
        end   = datetime.strptime(to_date,   "%Y-%m-%d") + timedelta(days=1)
    except Exception:
        start = datetime.utcnow() - timedelta(days=30)
        end   = datetime.utcnow()

    data = []
    if report_type == "sales":
        data = list(sales_invoices_col.find(
            {"created_at": {"$gte": start, "$lt": end}},
            {"_id": 0, "invoice_id": 1, "customer_id": 1,
             "gross_total": 1, "status": 1, "created_at": 1}
        ).sort("created_at", -1))
        for d in data:
            c = customers_col.find_one({"customer_id": d.get("customer_id")}, {"name": 1, "_id": 0}) or {}
            d["customer_name"] = c.get("name", "")

    elif report_type == "purchases":
        data = list(purchase_orders_col.find(
            {"created_at": {"$gte": start, "$lt": end}},
            {"_id": 0, "po_id": 1, "supplier_id": 1,
             "gross_total": 1, "status": 1, "created_at": 1}
        ).sort("created_at", -1))
        for d in data:
            s = suppliers_col.find_one({"supplier_id": d.get("supplier_id")}, {"name": 1, "_id": 0}) or {}
            d["supplier_name"] = s.get("name", "")

    elif report_type == "stock":
        data = list(stock_col.aggregate([
            {"$lookup": {"from": "products", "localField": "product_id",
                         "foreignField": "product_id", "as": "product"}},
            {"$unwind": {"path": "$product", "preserveNullAndEmptyArrays": True}},
            {"$project": {
                "_id": 0,
                "product_id": 1, "quantity": 1,
                "product_name": "$product.name",
                "category":     "$product.category",
                "unit_price":   "$product.unit_price",
                "uom":          "$product.uom",
                "value":        {"$multiply": ["$quantity", {"$ifNull": ["$product.unit_price", 0]}]}
            }},
            {"$sort": {"value": -1}}
        ]))

    # Export to CSV
    if fmt == "csv" and data:
        output = io.StringIO()
        keys   = list(data[0].keys()) if data else []
        writer = csv.DictWriter(output, fieldnames=keys)
        writer.writeheader()
        for row in data:
            clean = {k: str(v) if not isinstance(v, (int, float, str, bool, type(None))) else v
                     for k, v in row.items()}
            writer.writerow(clean)
        return Response(
            output.getvalue(),
            mimetype="text/csv",
            headers={"Content-Disposition": f"attachment;filename=report_{report_type}_{from_date}.csv"}
        )

    return render_template("reports/custom.html",
                           report_type=report_type, from_date=from_date,
                           to_date=to_date, group_by=group_by,
                           data=data[:500])


# ══════════════════════════════════════════════════════════════════
# PHASE 6 — MULTI-CURRENCY
# ══════════════════════════════════════════════════════════════════

@advanced_bp.route("/currencies")
@login_required
@permission_required("gl.view")
def currency_list():
    currencies = list(currencies_col.find({}, {"_id": 0}).sort("code", 1))
    return render_template("enterprise/currency_list.html", currencies=currencies)


@advanced_bp.route("/currencies/update-rates", methods=["POST"])
@login_required
@permission_required("gl.post")
def update_forex_rates():
    """Manually update forex rates (or fetch from API in production)."""
    f   = request.form
    for key in f:
        if key.startswith("rate_"):
            code = key[5:]
            rate = float(f[key] or 0)
            currencies_col.update_one(
                {"code": code},
                {"$set": {"code": code, "rate_to_inr": rate,
                          "updated_at": datetime.utcnow()}},
                upsert=True
            )
            forex_col.insert_one({
                "code": code, "rate_to_inr": rate,
                "date": datetime.utcnow().strftime("%Y-%m-%d"),
                "source": "manual"
            })

    flash("Forex rates updated.", "success")
    return redirect(url_for("advanced.currency_list"))


@advanced_bp.route("/api/forex/<code>")
@login_required
def get_forex_rate(code):
    curr = currencies_col.find_one({"code": code.upper()}, {"_id": 0})
    if not curr:
        return jsonify({"rate": 1.0, "code": code})
    return jsonify({"rate": curr.get("rate_to_inr", 1.0), "code": code})


# ══════════════════════════════════════════════════════════════════
# PHASE 7 — MANUFACTURING / BOM
# ══════════════════════════════════════════════════════════════════

@advanced_bp.route("/manufacturing/bom")
@login_required
@permission_required("products.view")
def bom_list():
    boms = list(bom_col.find({}, {"_id": 0}).sort("created_at", -1))
    return render_template("manufacturing/bom_list.html", boms=boms)


@advanced_bp.route("/manufacturing/bom/create", methods=["GET", "POST"])
@login_required
@permission_required("products.create")
def create_bom():
    products_list = list(products_col.find({}, {"_id": 0}).sort("name", 1))

    if request.method == "POST":
        f        = request.form
        bom_id   = f"BOM{_next_seq('bom_id'):05d}"
        prod_id  = f.get("product_id", "")
        prod     = products_col.find_one({"product_id": prod_id}, {"_id": 0}) or {}

        # Parse components
        comp_ids   = f.getlist("comp_product_id[]")
        comp_qtys  = f.getlist("comp_quantity[]")
        comp_uoms  = f.getlist("comp_uom[]")
        components = []
        for i, cid in enumerate(comp_ids):
            if not cid: continue
            cp = products_col.find_one({"product_id": cid}, {"_id": 0}) or {}
            components.append({
                "product_id":   cid,
                "product_name": cp.get("name", ""),
                "quantity":     float(comp_qtys[i]) if i < len(comp_qtys) else 1,
                "uom":          (comp_uoms[i] if i < len(comp_uoms) else "") or cp.get("uom", "PCS"),
                "unit_price":   cp.get("unit_price", 0),
            })

        bom_cost = sum(c["quantity"] * c["unit_price"] for c in components)

        doc = {
            "bom_id":         bom_id,
            "product_id":     prod_id,
            "product_name":   prod.get("name", ""),
            "output_qty":     float(f.get("output_qty", 1)),
            "output_uom":     f.get("output_uom", "PCS"),
            "components":     components,
            "bom_cost":       bom_cost,
            "notes":          f.get("notes", ""),
            "is_active":      True,
            "version":        1,
            "created_by":     session.get("username"),
            "created_at":     datetime.utcnow(),
        }
        bom_col.insert_one(doc)
        flash(f"BOM {bom_id} created for {prod.get('name','')} with {len(components)} components.", "success")
        return redirect(url_for("advanced.bom_list"))

    return render_template("manufacturing/bom_form.html", products=products_list)


@advanced_bp.route("/manufacturing/production-orders")
@login_required
@permission_required("products.view")
def production_order_list():
    orders = list(production_col.find({}, {"_id": 0}).sort("created_at", -1))
    return render_template("manufacturing/production_list.html", orders=orders)


@advanced_bp.route("/manufacturing/production-orders/create", methods=["GET", "POST"])
@login_required
@permission_required("products.create")
def create_production_order():
    boms = list(bom_col.find({"is_active": True}, {"_id": 0}).sort("product_name", 1))

    if request.method == "POST":
        f      = request.form
        po_id  = f"PRO{_next_seq('production_order_id'):05d}"
        bom_id = f.get("bom_id", "")
        bom    = bom_col.find_one({"bom_id": bom_id}, {"_id": 0}) or {}
        qty    = float(f.get("quantity", 1))

        # Calculate material requirements
        requirements = []
        for comp in bom.get("components", []):
            required = comp["quantity"] * qty
            current  = (stock_col.find_one({"product_id": comp["product_id"]}, {"quantity": 1, "_id": 0}) or {}).get("quantity", 0)
            requirements.append({
                **comp,
                "required":   required,
                "available":  current,
                "shortfall":  max(0, required - current),
            })

        doc = {
            "production_id": po_id,
            "bom_id":        bom_id,
            "product_id":    bom.get("product_id", ""),
            "product_name":  bom.get("product_name", ""),
            "planned_qty":   qty,
            "produced_qty":  0,
            "output_uom":    bom.get("output_uom", "PCS"),
            "start_date":    f.get("start_date", ""),
            "end_date":      f.get("end_date", ""),
            "requirements":  requirements,
            "status":        "PLANNED",  # PLANNED/IN_PROGRESS/COMPLETED/CANCELLED
            "notes":         f.get("notes", ""),
            "created_by":    session.get("username"),
            "created_at":    datetime.utcnow(),
        }
        production_col.insert_one(doc)
        shortfalls = [r for r in requirements if r["shortfall"] > 0]
        msg = f"Production Order {po_id} created."
        if shortfalls:
            msg += f" Warning: {len(shortfalls)} material(s) have shortfalls — raise POs."
        flash(msg, "success" if not shortfalls else "warning")
        return redirect(url_for("advanced.production_order_detail", production_id=po_id))

    return render_template("manufacturing/production_form.html", boms=boms)


@advanced_bp.route("/manufacturing/production-orders/<production_id>")
@login_required
@permission_required("products.view")
def production_order_detail(production_id):
    order = production_col.find_one({"production_id": production_id}, {"_id": 0})
    if not order:
        flash("Production order not found.", "danger")
        return redirect(url_for("advanced.production_order_list"))
    return render_template("manufacturing/production_detail.html", order=order)


@advanced_bp.route("/manufacturing/production-orders/<production_id>/start", methods=["POST"])
@login_required
@permission_required("gr.post")
def start_production(production_id):
    """Start production — consume raw materials from stock."""
    order = production_col.find_one({"production_id": production_id}, {"_id": 0})
    if not order or order["status"] != "PLANNED":
        flash("Can only start a PLANNED order.", "warning")
        return redirect(url_for("advanced.production_order_detail", production_id=production_id))

    # Consume materials
    for req in order.get("requirements", []):
        stock_col.update_one(
            {"product_id": req["product_id"]},
            {"$inc": {"quantity": -req["required"]}},
            upsert=True
        )

    production_col.update_one(
        {"production_id": production_id},
        {"$set": {"status": "IN_PROGRESS", "started_at": datetime.utcnow(),
                  "started_by": session.get("username")}}
    )
    flash(f"Production started. Raw materials consumed from stock.", "success")
    return redirect(url_for("advanced.production_order_detail", production_id=production_id))


@advanced_bp.route("/manufacturing/production-orders/<production_id>/complete", methods=["POST"])
@login_required
@permission_required("gr.post")
def complete_production(production_id):
    """Complete production — add finished goods to stock."""
    order    = production_col.find_one({"production_id": production_id}, {"_id": 0})
    qty_prod = float(request.form.get("produced_qty", order.get("planned_qty", 0)))

    # Add to stock
    stock_col.update_one(
        {"product_id": order["product_id"]},
        {"$inc": {"quantity": qty_prod}},
        upsert=True
    )
    production_col.update_one(
        {"production_id": production_id},
        {"$set": {"status": "COMPLETED", "produced_qty": qty_prod,
                  "completed_at": datetime.utcnow(),
                  "completed_by": session.get("username")}}
    )
    flash(f"Production completed. {qty_prod} {order.get('output_uom','units')} added to stock.", "success")
    return redirect(url_for("advanced.production_order_detail", production_id=production_id))


# ══════════════════════════════════════════════════════════════════
# PHASE 8 — INFRASTRUCTURE & AUDIT
# ══════════════════════════════════════════════════════════════════

@advanced_bp.route("/admin/audit-log")
@login_required
@admin_required
def audit_log_viewer():
    """View and search the audit log."""
    page      = int(request.args.get("page", 1))
    per_page  = 50
    doc_type  = request.args.get("doc_type", "")
    actor     = request.args.get("actor", "")
    action    = request.args.get("action", "")
    from_date = request.args.get("from", "")
    to_date   = request.args.get("to", "")

    query = {}
    if doc_type: query["document_type"] = doc_type
    if actor:    query["actor"] = {"$regex": actor, "$options": "i"}
    if action:   query["action"] = action
    if from_date or to_date:
        dt_q = {}
        if from_date:
            try: dt_q["$gte"] = datetime.strptime(from_date, "%Y-%m-%d")
            except: pass
        if to_date:
            try: dt_q["$lte"] = datetime.strptime(to_date, "%Y-%m-%d") + timedelta(days=1)
            except: pass
        if dt_q: query["timestamp"] = dt_q

    total  = audit_log_col.count_documents(query)
    logs   = list(audit_log_col.find(
        query, {"_id": 0}
    ).sort("timestamp", -1).skip((page-1)*per_page).limit(per_page))

    pages  = (total + per_page - 1) // per_page

    return render_template("admin/audit_log.html",
                           logs=logs, page=page, pages=pages, total=total,
                           doc_type=doc_type, actor=actor, action=action,
                           from_date=from_date, to_date=to_date)


@advanced_bp.route("/admin/system-health")
@login_required
@admin_required
def system_health():
    """System health dashboard."""
    from db import db as _db

    # DB stats
    try:
        db_stats = _db.command("dbstats")
        db_size_mb = round(db_stats.get("dataSize", 0) / 1024 / 1024, 2)
        storage_mb = round(db_stats.get("storageSize", 0) / 1024 / 1024, 2)
    except Exception:
        db_size_mb = storage_mb = 0

    # Collection counts
    collections = {}
    for coll in ["users", "purchase_orders", "sales_invoices", "ap_invoices",
                 "products", "customers", "suppliers", "stock", "gl_entries",
                 "approval_requests", "employees", "payroll", "audit_log",
                 "security_log", "rate_limits"]:
        try:
            collections[coll] = _db[coll].count_documents({})
        except Exception:
            collections[coll] = 0

    # Recent errors from security log
    recent_errors = list(system_log_col.find(
        {}, {"_id": 0}
    ).sort("ts", -1).limit(20))

    # Uptime proxy — earliest audit log entry
    earliest = audit_log_col.find_one({}, {"timestamp": 1, "_id": 0},
                                       sort=[("timestamp", 1)])

    return render_template("admin/system_health.html",
                           db_size_mb=db_size_mb,
                           storage_mb=storage_mb,
                           collections=collections,
                           recent_errors=recent_errors,
                           earliest=earliest)


@advanced_bp.route("/admin/data-export")
@login_required
@admin_required
def data_export():
    """GDPR/portability data export."""
    return render_template("admin/data_export.html")


@advanced_bp.route("/admin/data-export/<entity>")
@login_required
@admin_required
def export_entity(entity):
    """Export any collection as JSON."""
    allowed = {
        "customers":   customers_col,
        "suppliers":   suppliers_col,
        "products":    products_col,
        "employees":   employees_col,
        "invoices":    sales_invoices_col,
        "purchase_orders": purchase_orders_col,
        "gl_entries":  gl_entries_col,
    }
    if entity not in allowed:
        flash("Invalid entity.", "danger")
        return redirect(url_for("advanced.data_export"))

    data = list(allowed[entity].find({}, {"_id": 0}))
    # Convert datetime objects to strings
    def serialise(obj):
        if isinstance(obj, datetime):
            return obj.isoformat()
        raise TypeError(f"Not serializable: {type(obj)}")

    json_bytes = json.dumps(data, default=serialise, indent=2).encode()
    return send_file(
        io.BytesIO(json_bytes),
        mimetype="application/json",
        as_attachment=True,
        download_name=f"erp_export_{entity}_{datetime.utcnow().strftime('%Y%m%d')}.json",
    )


@advanced_bp.route("/admin/tally-export")
@login_required
@admin_required
def tally_export():
    """Export transactions in Tally XML format."""
    month    = request.args.get("month", datetime.utcnow().strftime("%Y-%m"))
    try:
        y, m = int(month[:4]), int(month[5:7])
        start = datetime(y, m, 1)
        end   = datetime(y, m+1, 1) if m < 12 else datetime(y+1, 1, 1)
    except Exception:
        start = datetime.utcnow().replace(day=1)
        end   = datetime.utcnow()

    invoices = list(sales_invoices_col.find(
        {"created_at": {"$gte": start, "$lt": end}},
        {"_id": 0}
    ))
    company  = company_col.find_one({}, {"_id": 0}) or {}

    # Build Tally XML
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<ENVELOPE>', '<HEADER>',
             f'<TALLYREQUEST>Import Data</TALLYREQUEST>',
             '</HEADER>', '<BODY>', '<IMPORTDATA>',
             '<REQUESTDESC>', '<REPORTNAME>Vouchers</REPORTNAME>',
             '</REQUESTDESC>', '<REQUESTDATA>']

    for inv in invoices:
        cust = customers_col.find_one({"customer_id": inv.get("customer_id")}, {"_id": 0}) or {}
        inv_date = inv.get("created_at", datetime.utcnow())
        date_str = inv_date.strftime("%Y%m%d") if hasattr(inv_date, "strftime") else str(inv_date)[:10].replace("-","")

        lines += [
            '<TALLYMESSAGE xmlns:UDF="TallyUDF">',
            '<VOUCHER VCHTYPE="Sales" ACTION="Create">',
            f'<DATE>{date_str}</DATE>',
            f'<VOUCHERNUMBER>{inv.get("invoice_id","")}</VOUCHERNUMBER>',
            f'<PARTYLEDGERNAME>{cust.get("name","")}</PARTYLEDGERNAME>',
            f'<AMOUNT>-{inv.get("gross_total",0)}</AMOUNT>',
            '<ALLLEDGERENTRIES.LIST>',
            f'<LEDGERNAME>Sales</LEDGERNAME>',
            f'<AMOUNT>-{inv.get("subtotal",0)}</AMOUNT>',
            '</ALLLEDGERENTRIES.LIST>',
            '</VOUCHER>', '</TALLYMESSAGE>',
        ]

    lines += ['</REQUESTDATA>', '</IMPORTDATA>', '</BODY>', '</ENVELOPE>']
    xml_content = "\n".join(lines)

    return send_file(
        io.BytesIO(xml_content.encode()),
        mimetype="application/xml",
        as_attachment=True,
        download_name=f"tally_export_{month}.xml",
    )


def _next_seq(name: str) -> int:
    from db import get_next_sequence
    return get_next_sequence(name)
