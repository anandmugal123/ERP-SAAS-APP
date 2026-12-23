"""
routes/api.py
=============
RESTful JSON API for ERP Suite.
All endpoints require a valid API key passed as X-API-Key header.
API keys are stored in MongoDB (api_keys collection).
"""

from flask import Blueprint, request, jsonify, session
from datetime import datetime
from functools import wraps
from db import (
    db, purchase_orders_col, sales_orders_col, sales_invoices_col,
    stock_col, products_col, suppliers_col, customers_col,
    employees_col, ap_invoices_col, approval_requests_col,
    gst_transactions_col, get_next_so_id, get_next_customer_id
)
from utils.tax import calculate_tax
from bson import ObjectId

api_bp = Blueprint("api", __name__, url_prefix="/api/v1")

api_keys_col = db["api_keys"]


# ── Auth middleware ───────────────────────────────────────────────

def require_api_key(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        key = request.headers.get("X-API-Key") or request.args.get("api_key")
        if not key:
            return jsonify({"error": "API key required. Pass X-API-Key header."}), 401
        rec = api_keys_col.find_one({"key": key, "is_active": True})
        if not rec:
            return jsonify({"error": "Invalid or inactive API key."}), 403
        # Update last used
        api_keys_col.update_one({"key": key}, {"$set": {"last_used": datetime.utcnow()}})
        request.api_key_record = rec
        return f(*args, **kwargs)
    return decorated


def require_scope(scope):
    def decorator(f):
        @wraps(f)
        def decorated(*args, **kwargs):
            rec = getattr(request, "api_key_record", {})
            scopes = rec.get("scopes", [])
            if scope not in scopes and "admin" not in scopes:
                return jsonify({"error": f"Scope '{scope}' required."}), 403
            return f(*args, **kwargs)
        return decorated
    return decorator


def clean(doc):
    """Remove MongoDB _id and convert datetime to ISO string."""
    if doc is None:
        return None
    d = {k: v for k, v in doc.items() if k != "_id"}
    for k, v in d.items():
        if isinstance(v, datetime):
            d[k] = v.isoformat()
        elif isinstance(v, list):
            d[k] = [clean(i) if isinstance(i, dict) else
                    (v.isoformat() if isinstance(i, datetime) else i) for i in v]
    return d


# ── API Key management (admin only via web, not API) ──────────────

def create_api_key(name: str, scopes: list, created_by: str) -> dict:
    import secrets
    key = "erp_" + secrets.token_urlsafe(32)
    doc = {
        "key": key, "name": name, "scopes": scopes,
        "is_active": True, "created_by": created_by,
        "created_at": datetime.utcnow(), "last_used": None,
    }
    api_keys_col.insert_one(doc)
    return doc


# ══════════════════════════════════════════════════════════════════
# META
# ══════════════════════════════════════════════════════════════════

@api_bp.route("/", methods=["GET"])
def api_root():
    return jsonify({
        "name":    "ERP Suite REST API",
        "version": "1.0",
        "base":    "/api/v1",
        "auth":    "X-API-Key header required",
        "endpoints": {
            "GET  /health":                    "Health check (no auth)",
            "GET  /dashboard/kpis":            "Dashboard KPIs",
            "GET  /products":                  "List products",
            "GET  /products/:id":              "Get product",
            "GET  /stock":                     "Stock levels",
            "GET  /stock/:product_id":         "Single product stock",
            "GET  /suppliers":                 "List suppliers",
            "GET  /customers":                 "List customers",
            "POST /customers":                 "Create customer",
            "GET  /purchase-orders":           "List POs",
            "GET  /purchase-orders/:id":       "Get PO",
            "GET  /sales-orders":              "List SOs",
            "POST /sales-orders":              "Create SO",
            "GET  /sales-orders/:id":          "Get SO",
            "GET  /invoices":                  "List sales invoices",
            "GET  /invoices/:id":              "Get invoice",
            "GET  /ap-invoices":               "List AP invoices",
            "GET  /employees":                 "List employees",
            "GET  /approvals/pending":         "Pending approvals",
            "GET  /gst/summary":              "GST summary",
            "GET  /reports/stock-valuation":   "Stock valuation report",
        }
    })


@api_bp.route("/health", methods=["GET"])
def health():
    try:
        db.command("ping")
        db_status = "connected"
    except Exception as e:
        db_status = f"error: {e}"
    return jsonify({
        "status":    "ok" if db_status == "connected" else "degraded",
        "database":  db_status,
        "timestamp": datetime.utcnow().isoformat(),
        "version":   "1.0",
    })


# ══════════════════════════════════════════════════════════════════
# DASHBOARD
# ══════════════════════════════════════════════════════════════════

@api_bp.route("/dashboard/kpis", methods=["GET"])
@require_api_key
@require_scope("read")
def dashboard_kpis():
    total_pos        = purchase_orders_col.count_documents({})
    total_customers  = customers_col.count_documents({})
    total_products   = products_col.count_documents({})
    pending_approvals = approval_requests_col.count_documents({"status": "PENDING"})

    ar_pipe = list(sales_invoices_col.aggregate([
        {"$group": {"_id": None, "total": {"$sum": "$balance_due"}}}]))
    ar_outstanding = ar_pipe[0]["total"] if ar_pipe else 0

    ap_pipe = list(ap_invoices_col.aggregate([
        {"$match": {"status": {"$ne": "PAID"}}},
        {"$group": {"_id": None, "total": {"$sum": "$balance_due"}}}]))
    ap_outstanding = ap_pipe[0]["total"] if ap_pipe else 0

    low_stock = 0
    for s in stock_col.find({}, {"_id": 0}):
        p = products_col.find_one({"product_id": s.get("product_id")}, {"_id": 0}) or {}
        if s.get("quantity", 0) < p.get("min_stock", 0):
            low_stock += 1

    return jsonify({
        "total_purchase_orders": total_pos,
        "total_customers":       total_customers,
        "total_products":        total_products,
        "low_stock_alerts":      low_stock,
        "ar_outstanding":        round(ar_outstanding, 2),
        "ap_outstanding":        round(ap_outstanding, 2),
        "pending_approvals":     pending_approvals,
        "generated_at":          datetime.utcnow().isoformat(),
    })


# ══════════════════════════════════════════════════════════════════
# PRODUCTS
# ══════════════════════════════════════════════════════════════════

@api_bp.route("/products", methods=["GET"])
@require_api_key
@require_scope("read")
def list_products():
    page   = int(request.args.get("page", 1))
    limit  = min(int(request.args.get("limit", 50)), 200)
    skip   = (page - 1) * limit
    query  = {}
    if request.args.get("category"):
        query["category"] = request.args["category"]
    if request.args.get("search"):
        query["name"] = {"$regex": request.args["search"], "$options": "i"}
    total  = products_col.count_documents(query)
    items  = list(products_col.find(query, {"_id": 0}).skip(skip).limit(limit))
    return jsonify({"total": total, "page": page, "limit": limit, "data": items})


@api_bp.route("/products/<product_id>", methods=["GET"])
@require_api_key
@require_scope("read")
def get_product(product_id):
    p = products_col.find_one({"product_id": product_id}, {"_id": 0})
    if not p:
        return jsonify({"error": "Product not found"}), 404
    stock = stock_col.find_one({"product_id": product_id}, {"_id": 0}) or {}
    p["stock_quantity"] = stock.get("quantity", 0)
    return jsonify(p)


# ══════════════════════════════════════════════════════════════════
# STOCK
# ══════════════════════════════════════════════════════════════════

@api_bp.route("/stock", methods=["GET"])
@require_api_key
@require_scope("read")
def list_stock():
    items = []
    for s in stock_col.find({}, {"_id": 0}):
        p = products_col.find_one({"product_id": s["product_id"]}, {"_id": 0}) or {}
        items.append({
            "product_id":   s["product_id"],
            "product_name": p.get("name", ""),
            "quantity":     s.get("quantity", 0),
            "uom":          p.get("uom", ""),
            "min_stock":    p.get("min_stock", 0),
            "low_stock":    s.get("quantity", 0) < p.get("min_stock", 0),
            "unit_price":   p.get("unit_price", 0),
            "stock_value":  round(s.get("quantity", 0) * p.get("unit_price", 0), 2),
        })
    return jsonify({"total": len(items), "data": items})


@api_bp.route("/stock/<product_id>", methods=["GET"])
@require_api_key
@require_scope("read")
def get_stock(product_id):
    s = stock_col.find_one({"product_id": product_id}, {"_id": 0})
    if not s:
        return jsonify({"error": "No stock record found"}), 404
    p = products_col.find_one({"product_id": product_id}, {"_id": 0}) or {}
    return jsonify({
        "product_id":   product_id,
        "product_name": p.get("name", ""),
        "quantity":     s.get("quantity", 0),
        "min_stock":    p.get("min_stock", 0),
        "low_stock":    s.get("quantity", 0) < p.get("min_stock", 0),
    })


# ══════════════════════════════════════════════════════════════════
# SUPPLIERS & CUSTOMERS
# ══════════════════════════════════════════════════════════════════

@api_bp.route("/suppliers", methods=["GET"])
@require_api_key
@require_scope("read")
def list_suppliers():
    items = list(suppliers_col.find({}, {"_id": 0}).sort("name", 1))
    return jsonify({"total": len(items), "data": items})


@api_bp.route("/customers", methods=["GET"])
@require_api_key
@require_scope("read")
def list_customers():
    items = list(customers_col.find({}, {"_id": 0}).sort("name", 1))
    return jsonify({"total": len(items), "data": items})


@api_bp.route("/customers", methods=["POST"])
@require_api_key
@require_scope("write")
def create_customer():
    data = request.get_json()
    if not data or not data.get("name"):
        return jsonify({"error": "name is required"}), 400
    doc = {
        "customer_id":   get_next_customer_id(),
        "name":          data["name"],
        "email":         data.get("email", ""),
        "phone":         data.get("phone", ""),
        "address":       data.get("address", ""),
        "gstin":         data.get("gstin", ""),
        "credit_limit":  float(data.get("credit_limit", 0)),
        "payment_terms": str(data.get("payment_terms", "30")),
        "created_by":    "api",
        "created_at":    datetime.utcnow(),
        "is_active":     True,
    }
    customers_col.insert_one(doc)
    return jsonify(clean(doc)), 201


# ══════════════════════════════════════════════════════════════════
# PURCHASE ORDERS
# ══════════════════════════════════════════════════════════════════

@api_bp.route("/purchase-orders", methods=["GET"])
@require_api_key
@require_scope("read")
def list_pos():
    page   = int(request.args.get("page", 1))
    limit  = min(int(request.args.get("limit", 50)), 200)
    skip   = (page - 1) * limit
    query  = {}
    if request.args.get("status"):
        query["status"] = request.args["status"].upper()
    if request.args.get("supplier_id"):
        query["supplier_id"] = request.args["supplier_id"]
    total = purchase_orders_col.count_documents(query)
    items = list(purchase_orders_col.find(query, {"_id": 0})
                 .sort("created_at", -1).skip(skip).limit(limit))
    for i in items:
        if isinstance(i.get("created_at"), datetime):
            i["created_at"] = i["created_at"].isoformat()
    return jsonify({"total": total, "page": page, "limit": limit, "data": items})


@api_bp.route("/purchase-orders/<po_id>", methods=["GET"])
@require_api_key
@require_scope("read")
def get_po(po_id):
    po = purchase_orders_col.find_one({"po_id": po_id}, {"_id": 0})
    if not po:
        return jsonify({"error": "PO not found"}), 404
    return jsonify(clean(po))


# ══════════════════════════════════════════════════════════════════
# SALES ORDERS
# ══════════════════════════════════════════════════════════════════

@api_bp.route("/sales-orders", methods=["GET"])
@require_api_key
@require_scope("read")
def list_sos():
    page  = int(request.args.get("page", 1))
    limit = min(int(request.args.get("limit", 50)), 200)
    skip  = (page - 1) * limit
    query = {}
    if request.args.get("status"):
        query["status"] = request.args["status"].upper()
    if request.args.get("customer_id"):
        query["customer_id"] = request.args["customer_id"]
    total = sales_orders_col.count_documents(query)
    items = list(sales_orders_col.find(query, {"_id": 0})
                 .sort("created_at", -1).skip(skip).limit(limit))
    for i in items:
        if isinstance(i.get("created_at"), datetime):
            i["created_at"] = i["created_at"].isoformat()
    return jsonify({"total": total, "page": page, "limit": limit, "data": items})


@api_bp.route("/sales-orders", methods=["POST"])
@require_api_key
@require_scope("write")
def create_so():
    data = request.get_json()
    if not data:
        return jsonify({"error": "JSON body required"}), 400
    if not data.get("customer_id"):
        return jsonify({"error": "customer_id required"}), 400
    if not data.get("line_items"):
        return jsonify({"error": "line_items required"}), 400

    customer = customers_col.find_one({"customer_id": data["customer_id"]})
    if not customer:
        return jsonify({"error": "customer not found"}), 404

    lines = []
    for i, li in enumerate(data["line_items"], 1):
        qty   = float(li.get("quantity", 0))
        price = float(li.get("unit_price", 0))
        lines.append({
            "line_no":     i,
            "product_id":  li.get("product_id", ""),
            "description": li.get("description", ""),
            "uom":         li.get("uom", ""),
            "quantity":    qty,
            "unit_price":  price,
            "line_total":  round(qty * price, 2),
        })

    subtotal = round(sum(l["line_total"] for l in lines), 2)
    tax_type = data.get("tax_type", "IGST")
    tax_rate = float(data.get("tax_rate", 18))
    tax_info = calculate_tax(subtotal, tax_type, tax_rate)

    doc = {
        "so_id":        get_next_so_id(),
        "customer_id":  data["customer_id"],
        "order_date":   data.get("order_date", datetime.utcnow().strftime("%Y-%m-%d")),
        "delivery_date": data.get("delivery_date", ""),
        "payment_terms": data.get("payment_terms", "30"),
        "tax_type":     tax_type,
        "tax_rate":     tax_rate,
        "line_items":   lines,
        "subtotal":     subtotal,
        "tax_amount":   tax_info["tax_amount"],
        "gross_total":  tax_info["gross_total"],
        "notes":        data.get("notes", ""),
        "status":       "CONFIRMED",
        "approval_status": "NONE",
        "created_by":   "api",
        "created_at":   datetime.utcnow(),
    }
    sales_orders_col.insert_one(doc)
    return jsonify(clean(doc)), 201


@api_bp.route("/sales-orders/<so_id>", methods=["GET"])
@require_api_key
@require_scope("read")
def get_so(so_id):
    so = sales_orders_col.find_one({"so_id": so_id}, {"_id": 0})
    if not so:
        return jsonify({"error": "SO not found"}), 404
    return jsonify(clean(so))


# ══════════════════════════════════════════════════════════════════
# INVOICES
# ══════════════════════════════════════════════════════════════════

@api_bp.route("/invoices", methods=["GET"])
@require_api_key
@require_scope("read")
def list_invoices():
    page  = int(request.args.get("page", 1))
    limit = min(int(request.args.get("limit", 50)), 200)
    skip  = (page - 1) * limit
    query = {}
    if request.args.get("status"):
        query["status"] = request.args["status"].upper()
    total = sales_invoices_col.count_documents(query)
    items = list(sales_invoices_col.find(query, {"_id": 0})
                 .sort("created_at", -1).skip(skip).limit(limit))
    for i in items:
        if isinstance(i.get("created_at"), datetime):
            i["created_at"] = i["created_at"].isoformat()
    return jsonify({"total": total, "page": page, "limit": limit, "data": items})


@api_bp.route("/invoices/<invoice_id>", methods=["GET"])
@require_api_key
@require_scope("read")
def get_invoice(invoice_id):
    inv = sales_invoices_col.find_one({"invoice_id": invoice_id}, {"_id": 0})
    if not inv:
        return jsonify({"error": "Invoice not found"}), 404
    return jsonify(clean(inv))


# ══════════════════════════════════════════════════════════════════
# AP INVOICES
# ══════════════════════════════════════════════════════════════════

@api_bp.route("/ap-invoices", methods=["GET"])
@require_api_key
@require_scope("read")
def list_ap():
    query = {}
    if request.args.get("status"):
        query["status"] = request.args["status"].upper()
    items = list(ap_invoices_col.find(query, {"_id": 0}).sort("due_date", 1))
    for i in items:
        for k in ["created_at", "due_date"]:
            if isinstance(i.get(k), datetime):
                i[k] = i[k].isoformat()
    return jsonify({"total": len(items), "data": items})


# ══════════════════════════════════════════════════════════════════
# EMPLOYEES
# ══════════════════════════════════════════════════════════════════

@api_bp.route("/employees", methods=["GET"])
@require_api_key
@require_scope("read")
def list_employees():
    query = {"status": "Active"}
    if request.args.get("department"):
        query["department"] = request.args["department"]
    items = list(employees_col.find(query, {"_id": 0, "bank_account": 0, "pan_no": 0})
                 .sort("name", 1))
    return jsonify({"total": len(items), "data": items})


# ══════════════════════════════════════════════════════════════════
# APPROVALS
# ══════════════════════════════════════════════════════════════════

@api_bp.route("/approvals/pending", methods=["GET"])
@require_api_key
@require_scope("read")
def pending_approvals():
    items = list(approval_requests_col.find({"status": "PENDING"}, {"_id": 0})
                 .sort("created_at", 1))
    for i in items:
        if isinstance(i.get("created_at"), datetime):
            i["created_at"] = i["created_at"].isoformat()
    return jsonify({"total": len(items), "data": items})


# ══════════════════════════════════════════════════════════════════
# GST
# ══════════════════════════════════════════════════════════════════

@api_bp.route("/gst/summary", methods=["GET"])
@require_api_key
@require_scope("read")
def gst_summary():
    month = request.args.get("month", datetime.utcnow().strftime("%Y-%m"))
    try:
        from datetime import datetime as dt
        from dateutil.relativedelta import relativedelta
        start = dt.strptime(month + "-01", "%Y-%m-%d")
        end   = start + relativedelta(months=1)
    except Exception:
        return jsonify({"error": "Invalid month format. Use YYYY-MM"}), 400

    txns = list(gst_transactions_col.find(
        {"date": {"$gte": start, "$lt": end}}, {"_id": 0}))
    output = sum(t.get("tax_amount", 0) for t in txns if t.get("type") == "OUTPUT")
    input_ = sum(t.get("tax_amount", 0) for t in txns if t.get("type") == "INPUT")

    return jsonify({
        "month":          month,
        "output_gst":     round(output, 2),
        "input_gst_itc":  round(input_, 2),
        "net_gst_payable": round(output - input_, 2),
        "transactions":   len(txns),
    })


# ══════════════════════════════════════════════════════════════════
# REPORTS
# ══════════════════════════════════════════════════════════════════

@api_bp.route("/reports/stock-valuation", methods=["GET"])
@require_api_key
@require_scope("read")
def stock_valuation():
    items   = []
    total_v = 0
    for s in stock_col.find({}, {"_id": 0}):
        p    = products_col.find_one({"product_id": s["product_id"]}, {"_id": 0}) or {}
        qty  = float(s.get("quantity", 0))
        cost = float(p.get("unit_price", 0))
        val  = round(qty * cost, 2)
        total_v += val
        items.append({
            "product_id": s["product_id"],
            "name":       p.get("name", ""),
            "category":   p.get("category", ""),
            "quantity":   qty,
            "uom":        p.get("uom", ""),
            "unit_cost":  cost,
            "value":      val,
            "low_stock":  qty < float(p.get("min_stock", 0)),
        })
    items.sort(key=lambda x: x["value"], reverse=True)
    return jsonify({
        "total_stock_value": round(total_v, 2),
        "items":             len(items),
        "data":              items,
    })
