from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from datetime import datetime, date
from db import (assets_col, asset_depreciation_col, gst_transactions_col,
                warehouses_col, batches_col, products_col, stock_col,
                purchase_orders_col, sales_invoices_col, ap_invoices_col,
                employees_col, payroll_col, get_next_asset_id,
                get_next_warehouse_id, get_next_batch_id)
from auth import login_required, permission_required

assets_bp    = Blueprint("assets",    __name__, url_prefix="/fixed-assets")
gst_bp       = Blueprint("gst",       __name__, url_prefix="/gst")
warehouse_bp = Blueprint("warehouse", __name__, url_prefix="/warehouse")
reports_bp   = Blueprint("reports",   __name__, url_prefix="/reports")


# ═══════════════════════════════════════════════════════
# FIXED ASSETS
# ═══════════════════════════════════════════════════════

@assets_bp.route("/")
@login_required
@permission_required("assets.view")
def list_assets():
    assets = list(assets_col.find({}, {"_id": 0}).sort("created_at", -1))
    total_cost = sum(a.get("cost", 0) for a in assets)
    total_wdv  = sum(a.get("wdv", 0) for a in assets)
    return render_template("assets/list.html", assets=assets,
                           total_cost=total_cost, total_wdv=total_wdv)


@assets_bp.route("/create", methods=["GET", "POST"])
@login_required
@permission_required("assets.create")
def create_asset():
    if request.method == "POST":
        f    = request.form
        cost = float(f.get("cost", 0) or 0)
        ast_id = get_next_asset_id()
        doc = {
            "asset_id":    ast_id,
            "name":        f.get("name","").strip(),
            "category":    f.get("category",""),
            "description": f.get("description","").strip(),
            "purchase_date": f.get("purchase_date") or datetime.utcnow().strftime("%Y-%m-%d"),
            "cost":        cost,
            "salvage_value": float(f.get("salvage_value", 0) or 0),
            "useful_life_years": int(f.get("useful_life_years", 5) or 5),
            "depreciation_method": f.get("depreciation_method","SLM"),
            "wdv":         cost,
            "accumulated_depreciation": 0,
            "location":    f.get("location","").strip(),
            "status":      "Active",
            "created_by":  session.get("username"),
            "created_at":  datetime.utcnow(),
        }
        assets_col.insert_one(doc)
        flash(f"Asset {ast_id} registered.", "success")
        return redirect(url_for("assets.list_assets"))
    categories = ["Land & Building","Plant & Machinery","Furniture & Fixtures",
                  "Vehicles","Computers & IT","Office Equipment","Other"]
    return render_template("assets/form.html", asset={}, categories=categories)


@assets_bp.route("/<asset_id>/depreciate", methods=["POST"])
@login_required
@permission_required("assets.depreciate")
def run_depreciation(asset_id):
    asset = assets_col.find_one({"asset_id": asset_id})
    if not asset:
        flash("Asset not found.", "danger")
        return redirect(url_for("assets.list_assets"))
    cost     = float(asset.get("cost", 0))
    salvage  = float(asset.get("salvage_value", 0))
    life     = int(asset.get("useful_life_years", 5))
    method   = asset.get("depreciation_method", "SLM")
    wdv      = float(asset.get("wdv", cost))
    year     = request.form.get("year", str(datetime.utcnow().year))

    if method == "SLM":
        dep_amount = round((cost - salvage) / life, 2)
    else:  # WDV 20%
        dep_amount = round(wdv * 0.20, 2)

    dep_amount = min(dep_amount, max(wdv - salvage, 0))
    new_wdv    = round(wdv - dep_amount, 2)
    new_accum  = round(asset.get("accumulated_depreciation", 0) + dep_amount, 2)

    assets_col.update_one({"asset_id": asset_id}, {"$set": {
        "wdv": new_wdv, "accumulated_depreciation": new_accum,
    }})
    asset_depreciation_col.insert_one({
        "asset_id": asset_id, "year": year, "method": method,
        "amount": dep_amount, "wdv_after": new_wdv,
        "posted_by": session.get("username"), "posted_at": datetime.utcnow(),
    })
    flash(f"Depreciation ₹{dep_amount:,.2f} posted for {year}.", "success")
    return redirect(url_for("assets.list_assets"))


# ═══════════════════════════════════════════════════════
# GST
# ═══════════════════════════════════════════════════════

@gst_bp.route("/")
@login_required
@permission_required("gst.view")
def dashboard():
    month = request.args.get("month", datetime.utcnow().strftime("%Y-%m"))
    start = datetime.strptime(month + "-01", "%Y-%m-%d")
    from dateutil.relativedelta import relativedelta
    end   = start + relativedelta(months=1)
    txns  = list(gst_transactions_col.find({"date": {"$gte": start, "$lt": end}}, {"_id": 0}))
    output = [t for t in txns if t.get("type") == "OUTPUT"]
    input_ = [t for t in txns if t.get("type") == "INPUT"]
    total_output = sum(t.get("tax_amount", 0) for t in output)
    total_input  = sum(t.get("tax_amount", 0) for t in input_)
    net_gst = round(total_output - total_input, 2)
    return render_template("gst/dashboard.html", month=month, output=output, input_=input_,
                           total_output=total_output, total_input=total_input, net_gst=net_gst)


@gst_bp.route("/gstr1")
@login_required
@permission_required("gst.view")
def gstr1():
    month  = request.args.get("month", datetime.utcnow().strftime("%Y-%m"))
    start  = datetime.strptime(month + "-01", "%Y-%m-%d")
    from dateutil.relativedelta import relativedelta
    end    = start + relativedelta(months=1)
    txns   = list(gst_transactions_col.find({
        "type": "OUTPUT", "date": {"$gte": start, "$lt": end}
    }, {"_id": 0}))
    total_taxable = sum(t.get("taxable_amount", 0) for t in txns)
    total_tax     = sum(t.get("tax_amount", 0) for t in txns)
    return render_template("gst/gstr1.html", month=month, txns=txns,
                           total_taxable=total_taxable, total_tax=total_tax)


# ═══════════════════════════════════════════════════════
# WAREHOUSE & BATCH
# ═══════════════════════════════════════════════════════

@warehouse_bp.route("/")
@login_required
@permission_required("warehouse.view")
def list_warehouses():
    warehouses = list(warehouses_col.find({}, {"_id": 0}))
    return render_template("warehouse/list.html", warehouses=warehouses)


@warehouse_bp.route("/create", methods=["GET", "POST"])
@login_required
@permission_required("warehouse.manage")
def create_warehouse():
    if request.method == "POST":
        f = request.form
        wh_id = get_next_warehouse_id()
        warehouses_col.insert_one({
            "warehouse_id": wh_id,
            "name":         f.get("name","").strip(),
            "location":     f.get("location","").strip(),
            "manager":      f.get("manager","").strip(),
            "capacity":     f.get("capacity","").strip(),
            "is_active":    True,
            "created_by":   session.get("username"),
            "created_at":   datetime.utcnow(),
        })
        flash(f"Warehouse {wh_id} created.", "success")
        return redirect(url_for("warehouse.list_warehouses"))
    return render_template("warehouse/form.html")


@warehouse_bp.route("/batches")
@login_required
@permission_required("batch.view")
def list_batches():
    batches = list(batches_col.find({}, {"_id": 0}).sort("created_at", -1))
    return render_template("warehouse/batches.html", batches=batches)


@warehouse_bp.route("/batches/create", methods=["GET", "POST"])
@login_required
@permission_required("batch.create")
def create_batch():
    products = list(products_col.find({}, {"_id": 0}))
    warehouses = list(warehouses_col.find({"is_active": True}, {"_id": 0}))
    if request.method == "POST":
        f = request.form
        bat_id = get_next_batch_id()
        batches_col.insert_one({
            "batch_id":      bat_id,
            "product_id":    f.get("product_id"),
            "batch_no":      f.get("batch_no","").strip(),
            "warehouse_id":  f.get("warehouse_id",""),
            "manufacture_date": f.get("manufacture_date",""),
            "expiry_date":   f.get("expiry_date",""),
            "quantity":      float(f.get("quantity", 0) or 0),
            "unit_cost":     float(f.get("unit_cost", 0) or 0),
            "status":        "Active",
            "created_by":    session.get("username"),
            "created_at":    datetime.utcnow(),
        })
        flash(f"Batch {bat_id} created.", "success")
        return redirect(url_for("warehouse.list_batches"))
    return render_template("warehouse/batch_form.html", products=products, warehouses=warehouses)


# ═══════════════════════════════════════════════════════
# REPORTS
# ═══════════════════════════════════════════════════════

@reports_bp.route("/")
@login_required
@permission_required("reports.view")
def index():
    return render_template("reports/index.html")


@reports_bp.route("/stock-summary")
@login_required
@permission_required("reports.view")
def stock_summary():
    stock  = list(stock_col.find({}, {"_id": 0}))
    result = []
    total_value = 0
    for s in stock:
        prod = products_col.find_one({"product_id": s["product_id"]}, {"_id": 0}) or {}
        qty  = float(s.get("quantity", 0))
        cost = float(prod.get("unit_price", 0))
        val  = round(qty * cost, 2)
        total_value += val
        result.append({
            "product_id": s["product_id"],
            "name":       prod.get("name",""),
            "category":   prod.get("category",""),
            "quantity":   qty,
            "uom":        prod.get("uom",""),
            "unit_cost":  cost,
            "value":      val,
            "min_stock":  float(prod.get("min_stock", 0)),
            "low_stock":  qty < float(prod.get("min_stock", 0)),
        })
    result.sort(key=lambda x: x["value"], reverse=True)
    return render_template("reports/stock_summary.html", items=result, total_value=total_value)


@reports_bp.route("/purchase-summary")
@login_required
@permission_required("reports.view")
def purchase_summary():
    from_date = request.args.get("from", "")
    to_date   = request.args.get("to", "")
    query = {}
    if from_date:
        query.setdefault("created_at", {})["$gte"] = datetime.strptime(from_date, "%Y-%m-%d")
    if to_date:
        query.setdefault("created_at", {})["$lte"] = datetime.strptime(to_date, "%Y-%m-%d").replace(hour=23,minute=59)
    pos = list(purchase_orders_col.find(query, {"_id": 0}).sort("created_at", -1))
    total = sum(p.get("gross_total", 0) for p in pos)
    return render_template("reports/purchase_summary.html", pos=pos, total=total,
                           from_date=from_date, to_date=to_date)


@reports_bp.route("/sales-summary")
@login_required
@permission_required("reports.view")
def sales_summary():
    from_date = request.args.get("from", "")
    to_date   = request.args.get("to", "")
    query = {}
    if from_date:
        query.setdefault("created_at", {})["$gte"] = datetime.strptime(from_date, "%Y-%m-%d")
    if to_date:
        query.setdefault("created_at", {})["$lte"] = datetime.strptime(to_date, "%Y-%m-%d").replace(hour=23,minute=59)
    invoices = list(sales_invoices_col.find(query, {"_id": 0}).sort("created_at", -1))
    total_billed  = sum(i.get("gross_total", 0) for i in invoices)
    total_paid    = sum(i.get("paid_amount", 0) for i in invoices)
    total_pending = sum(i.get("balance_due", 0) for i in invoices)
    return render_template("reports/sales_summary.html", invoices=invoices,
                           total_billed=total_billed, total_paid=total_paid,
                           total_pending=total_pending, from_date=from_date, to_date=to_date)


@reports_bp.route("/payroll-summary")
@login_required
@permission_required("reports.view")
def payroll_summary():
    months = list(payroll_col.aggregate([
        {"$group": {"_id": "$month",
                    "total_gross": {"$sum": "$gross"},
                    "total_net":   {"$sum": "$net_salary"},
                    "total_pf":    {"$sum": "$pf"},
                    "total_tds":   {"$sum": "$tds"},
                    "headcount":   {"$sum": 1}}},
        {"$sort": {"_id": -1}}, {"$limit": 12}
    ]))
    return render_template("reports/payroll_summary.html", months=months)


@reports_bp.route("/expiry-alert")
@login_required
@permission_required("reports.view")
def expiry_alert():
    from datetime import timedelta
    today = datetime.utcnow().date()
    soon  = today + timedelta(days=90)
    batches = list(batches_col.find({
        "expiry_date": {"$ne": ""},
        "status": "Active"
    }, {"_id": 0}))
    expiring = []
    for b in batches:
        try:
            exp = datetime.strptime(b["expiry_date"], "%Y-%m-%d").date()
            days = (exp - today).days
            if days <= 90:
                prod = products_col.find_one({"product_id": b["product_id"]}, {"_id": 0}) or {}
                b["product_name"] = prod.get("name", b["product_id"])
                b["days_to_expiry"] = days
                b["expired"] = days < 0
                expiring.append(b)
        except Exception:
            pass
    expiring.sort(key=lambda x: x["days_to_expiry"])
    return render_template("reports/expiry_alert.html", batches=expiring)
