"""
routes/reorder.py
=================
Stock reorder management:
  - Reorder rules per product (min qty trigger, reorder qty, preferred supplier)
  - Auto-PO generation when stock falls below threshold
  - Notification centre for system alerts
  - Inter-warehouse transfer requests
"""

from flask import Blueprint, render_template, request, redirect, url_for, flash, session, jsonify
from datetime import datetime
from db import (
    db, stock_col, products_col, suppliers_col,
    purchase_orders_col, warehouses_col, get_next_po_id
)
from auth import login_required, permission_required
from utils.tax import calculate_tax

reorder_bp = Blueprint("reorder", __name__, url_prefix="/reorder")
notify_bp  = Blueprint("notify",  __name__, url_prefix="/notifications")
transfer_bp = Blueprint("transfer", __name__, url_prefix="/transfers")

reorder_rules_col  = db["reorder_rules"]
notifications_col  = db["notifications"]
transfers_col      = db["transfers"]


# ═══════════════════════════════════════════════════════════════
# REORDER RULES
# ═══════════════════════════════════════════════════════════════

@reorder_bp.route("/rules")
@login_required
@permission_required("stock.view")
def rule_list():
    rules    = list(reorder_rules_col.find({}, {"_id": 0}))
    products = {p["product_id"]: p for p in products_col.find({}, {"_id": 0})}
    stock    = {s["product_id"]: s.get("quantity", 0) for s in stock_col.find({}, {"_id": 0})}
    for r in rules:
        p = products.get(r["product_id"], {})
        r["product_name"]     = p.get("name", r["product_id"])
        r["current_stock"]    = stock.get(r["product_id"], 0)
        r["needs_reorder"]    = r["current_stock"] <= r.get("reorder_point", 0)
    return render_template("reorder/rule_list.html", rules=rules)


@reorder_bp.route("/rules/create", methods=["GET", "POST"])
@login_required
@permission_required("po.create")
def create_rule():
    products  = list(products_col.find({}, {"_id": 0}))
    suppliers = list(suppliers_col.find({}, {"_id": 0}))
    if request.method == "POST":
        f = request.form
        pid = f.get("product_id")
        existing = reorder_rules_col.find_one({"product_id": pid})
        if existing:
            reorder_rules_col.update_one({"product_id": pid}, {"$set": {
                "reorder_point":      float(f.get("reorder_point", 0) or 0),
                "reorder_qty":        float(f.get("reorder_qty", 0) or 0),
                "preferred_supplier": f.get("preferred_supplier", ""),
                "unit_price":         float(f.get("unit_price", 0) or 0),
                "tax_type":           f.get("tax_type", "IGST"),
                "tax_rate":           float(f.get("tax_rate", 18) or 18),
                "is_active":          True,
                "updated_at":         datetime.utcnow(),
            }})
            flash(f"Reorder rule updated for {pid}.", "success")
        else:
            reorder_rules_col.insert_one({
                "product_id":         pid,
                "reorder_point":      float(f.get("reorder_point", 0) or 0),
                "reorder_qty":        float(f.get("reorder_qty", 0) or 0),
                "preferred_supplier": f.get("preferred_supplier", ""),
                "unit_price":         float(f.get("unit_price", 0) or 0),
                "tax_type":           f.get("tax_type", "IGST"),
                "tax_rate":           float(f.get("tax_rate", 18) or 18),
                "is_active":          True,
                "created_by":         session.get("username"),
                "created_at":         datetime.utcnow(),
            })
            flash(f"Reorder rule created for {pid}.", "success")
        return redirect(url_for("reorder.rule_list"))
    return render_template("reorder/create_rule.html", products=products, suppliers=suppliers)


@reorder_bp.route("/run-check", methods=["POST"])
@login_required
@permission_required("po.create")
def run_reorder_check():
    """Check all active reorder rules and auto-create POs for items below threshold."""
    rules   = list(reorder_rules_col.find({"is_active": True}))
    created = []
    skipped = []

    for rule in rules:
        pid   = rule["product_id"]
        stock = stock_col.find_one({"product_id": pid}) or {}
        qty   = float(stock.get("quantity", 0))

        if qty > rule.get("reorder_point", 0):
            skipped.append(pid)
            continue

        # Check if there's already an open PO for this product
        existing_po = purchase_orders_col.find_one({
            "line_items.product_id": pid,
            "status": {"$in": ["OPEN", "PARTIAL"]},
        })
        if existing_po:
            skipped.append(f"{pid} (PO {existing_po['po_id']} pending)")
            continue

        supplier_id = rule.get("preferred_supplier")
        if not supplier_id:
            skipped.append(f"{pid} (no supplier configured)")
            continue

        prod = products_col.find_one({"product_id": pid}, {"_id": 0}) or {}
        reorder_qty = float(rule.get("reorder_qty", 1))
        unit_price  = float(rule.get("unit_price", prod.get("unit_price", 0)))
        subtotal    = round(reorder_qty * unit_price, 2)
        tax_info    = calculate_tax(subtotal, rule.get("tax_type", "IGST"),
                                    float(rule.get("tax_rate", 18)))

        po_id = get_next_po_id()
        po_doc = {
            "po_id":         po_id,
            "supplier_id":   supplier_id,
            "order_date":    datetime.utcnow().strftime("%Y-%m-%d"),
            "delivery_date": "",
            "tax_type":      rule.get("tax_type", "IGST"),
            "tax_rate":      float(rule.get("tax_rate", 18)),
            "line_items": [{
                "line_no":      1,
                "product_id":   pid,
                "description":  prod.get("name", pid) + " (Auto-reorder)",
                "uom":          prod.get("uom", "PCS"),
                "quantity":     reorder_qty,
                "unit_price":   unit_price,
                "line_total":   subtotal,
                "received_qty": 0,
            }],
            "subtotal":       subtotal,
            "tax_amount":     tax_info["tax_amount"],
            "gross_total":    tax_info["gross_total"],
            "notes":          f"Auto-generated by reorder system. Stock was {qty}, threshold {rule['reorder_point']}.",
            "status":         "OPEN",
            "approval_status": "NONE",
            "created_by":     session.get("username"),
            "created_at":     datetime.utcnow(),
            "auto_generated": True,
        }
        purchase_orders_col.insert_one(po_doc)

        # Create notification
        _create_notification(
            title=f"Auto-PO created: {po_id}",
            message=f"Stock of {prod.get('name', pid)} dropped to {qty} (threshold: {rule['reorder_point']}). PO {po_id} auto-created for {reorder_qty} units.",
            category="reorder",
            level="info",
            link=url_for("purchase_order.view_po", po_id=po_id),
        )
        created.append(po_id)

    if created:
        flash(f"Auto-reorder: {len(created)} PO(s) created — {', '.join(created)}", "success")
    if skipped:
        flash(f"Skipped {len(skipped)} product(s) — sufficient stock or existing PO.", "info")
    if not created and not skipped:
        flash("No active reorder rules found.", "warning")

    return redirect(url_for("reorder.rule_list"))


@reorder_bp.route("/rules/<product_id>/delete", methods=["POST"])
@login_required
@permission_required("po.create")
def delete_rule(product_id):
    reorder_rules_col.delete_one({"product_id": product_id})
    flash("Reorder rule deleted.", "success")
    return redirect(url_for("reorder.rule_list"))


# ═══════════════════════════════════════════════════════════════
# NOTIFICATIONS CENTRE
# ═══════════════════════════════════════════════════════════════

def _create_notification(title, message, category="general",
                          level="info", link="", for_roles=None):
    notifications_col.insert_one({
        "title":     title,
        "message":   message,
        "category":  category,
        "level":     level,
        "link":      link,
        "for_roles": for_roles or ["admin"],
        "read_by":   [],
        "created_at": datetime.utcnow(),
    })


@notify_bp.route("/")
@login_required
def notification_list():
    role  = session.get("role", "viewer")
    notifs = list(notifications_col.find(
        {"for_roles": {"$in": [role, "all"]}},
        {"_id": 1, "title": 1, "message": 1, "category": 1,
         "level": 1, "link": 1, "read_by": 1, "created_at": 1}
    ).sort("created_at", -1).limit(100))
    username = session.get("username", "")
    for n in notifs:
        n["_id"]    = str(n["_id"])
        n["is_read"] = username in n.get("read_by", [])
        if isinstance(n.get("created_at"), datetime):
            n["created_at_str"] = n["created_at"].strftime("%d %b %Y %H:%M")
    unread = sum(1 for n in notifs if not n["is_read"])
    return render_template("notifications/list.html", notifs=notifs, unread=unread)


@notify_bp.route("/<notif_id>/read", methods=["POST"])
@login_required
def mark_read(notif_id):
    try:
        from bson import ObjectId
        notifications_col.update_one(
            {"_id": ObjectId(notif_id)},
            {"$addToSet": {"read_by": session.get("username")}}
        )
    except Exception:
        pass
    return redirect(url_for("notify.notification_list"))


@notify_bp.route("/mark-all-read", methods=["POST"])
@login_required
def mark_all_read():
    role     = session.get("role", "viewer")
    username = session.get("username", "")
    notifications_col.update_many(
        {"for_roles": {"$in": [role, "all"]}},
        {"$addToSet": {"read_by": username}}
    )
    flash("All notifications marked as read.", "success")
    return redirect(url_for("notify.notification_list"))


@notify_bp.route("/api/count")
@login_required
def unread_count():
    role     = session.get("role", "viewer")
    username = session.get("username", "")
    count    = notifications_col.count_documents({
        "for_roles": {"$in": [role, "all"]},
        "read_by":   {"$nin": [username]},
    })
    return jsonify({"count": count})


# ═══════════════════════════════════════════════════════════════
# INTER-WAREHOUSE TRANSFERS
# ═══════════════════════════════════════════════════════════════

def _get_next_transfer_id():
    from db import get_next_sequence
    return f"TRF{get_next_sequence('transfer_id'):05d}"


@transfer_bp.route("/")
@login_required
@permission_required("warehouse.view")
def list_transfers():
    transfers = list(transfers_col.find({}, {"_id": 0}).sort("created_at", -1).limit(100))
    for t in transfers:
        if isinstance(t.get("created_at"), datetime):
            t["created_at_str"] = t["created_at"].strftime("%d %b %Y %H:%M")
    return render_template("warehouse/transfers.html", transfers=transfers)


@transfer_bp.route("/create", methods=["GET", "POST"])
@login_required
@permission_required("warehouse.manage")
def create_transfer():
    warehouses = list(warehouses_col.find({"is_active": True}, {"_id": 0}))
    products   = list(products_col.find({}, {"_id": 0}))
    stock_map  = {s["product_id"]: s.get("quantity", 0)
                  for s in stock_col.find({}, {"_id": 0})}

    if request.method == "POST":
        f           = request.form
        product_id  = f.get("product_id")
        from_wh     = f.get("from_warehouse")
        to_wh       = f.get("to_warehouse")
        qty         = float(f.get("quantity", 0) or 0)

        if from_wh == to_wh:
            flash("Source and destination warehouses must be different.", "danger")
            return render_template("warehouse/transfer_form.html",
                                   warehouses=warehouses, products=products, stock_map=stock_map)

        avail = stock_map.get(product_id, 0)
        if qty > avail:
            flash(f"Insufficient stock. Available: {avail}", "danger")
            return render_template("warehouse/transfer_form.html",
                                   warehouses=warehouses, products=products, stock_map=stock_map)

        trf_id = _get_next_transfer_id()
        transfers_col.insert_one({
            "transfer_id":     trf_id,
            "product_id":      product_id,
            "from_warehouse":  from_wh,
            "to_warehouse":    to_wh,
            "quantity":        qty,
            "notes":           f.get("notes", ""),
            "status":          "COMPLETED",
            "created_by":      session.get("username"),
            "created_at":      datetime.utcnow(),
        })

        # Stock stays the same total — just a location change
        # In a bin-location system this would move between warehouse-specific stock docs
        # For now we log it and it's traceable via transfer history

        flash(f"Transfer {trf_id} recorded: {qty} units of {product_id} from {from_wh} to {to_wh}.", "success")
        return redirect(url_for("transfer.list_transfers"))

    return render_template("warehouse/transfer_form.html",
                           warehouses=warehouses, products=products, stock_map=stock_map)


# ═══════════════════════════════════════════════════════════════
# API KEY MANAGEMENT (admin web UI)
# ═══════════════════════════════════════════════════════════════

settings_bp = Blueprint("settings", __name__, url_prefix="/settings")
from routes.api import create_api_key, api_keys_col


@settings_bp.route("/api-keys")
@login_required
def api_keys():
    from auth import admin_required
    if session.get("role") != "admin":
        flash("Admin access required.", "danger")
        return redirect(url_for("index"))
    keys = list(api_keys_col.find({}, {"key": 1, "name": 1, "scopes": 1,
                                        "is_active": 1, "created_at": 1,
                                        "last_used": 1, "_id": 1}))
    for k in keys:
        k["_id"] = str(k["_id"])
        if isinstance(k.get("created_at"), datetime):
            k["created_at_str"] = k["created_at"].strftime("%d %b %Y")
        if isinstance(k.get("last_used"), datetime):
            k["last_used_str"] = k["last_used"].strftime("%d %b %Y %H:%M")
        else:
            k["last_used_str"] = "Never"
        # Mask key for display
        raw = k.get("key", "")
        k["key_masked"] = raw[:8] + "..." + raw[-6:] if len(raw) > 14 else raw
    return render_template("settings/api_keys.html", keys=keys)


@settings_bp.route("/api-keys/create", methods=["POST"])
@login_required
def create_api_key_route():
    if session.get("role") != "admin":
        flash("Admin access required.", "danger")
        return redirect(url_for("index"))
    name   = request.form.get("name", "").strip()
    scopes = request.form.getlist("scopes")
    if not name or not scopes:
        flash("Name and at least one scope required.", "danger")
        return redirect(url_for("settings.api_keys"))
    doc = create_api_key(name, scopes, session.get("username"))
    flash(f"API key created: {doc['key']} — Save it now, it won't be shown again.", "success")
    return redirect(url_for("settings.api_keys"))


@settings_bp.route("/api-keys/<key_id>/revoke", methods=["POST"])
@login_required
def revoke_api_key(key_id):
    if session.get("role") != "admin":
        flash("Admin access required.", "danger")
        return redirect(url_for("index"))
    from bson import ObjectId
    try:
        api_keys_col.update_one({"_id": ObjectId(key_id)}, {"$set": {"is_active": False}})
        flash("API key revoked.", "success")
    except Exception:
        flash("Invalid key ID.", "danger")
    return redirect(url_for("settings.api_keys"))
