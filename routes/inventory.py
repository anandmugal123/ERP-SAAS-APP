from flask import Blueprint, render_template, request, redirect, url_for, flash
from db import (
    purchase_orders_col, suppliers_col, products_col, stock_col,
    transactions_col, company_col
)
from dto.dtos import CompanyDTO
from auth import login_required, permission_required, admin_required
from datetime import datetime

inventory_bp = Blueprint("inventory", __name__, url_prefix="/inventory")


# ─── COMPANY ─────────────────────────────────────────────────────────────────
@inventory_bp.route("/company", methods=["GET", "POST"])
@login_required
@permission_required("company.view")
def company():
    existing = company_col.find_one({}, {"_id": 0})
    if request.method == "POST":
        from auth import has_permission
        if not has_permission("company.edit"):
            flash("You don't have permission to edit company details.", "danger")
            return redirect(url_for("inventory.company"))
        dto = CompanyDTO(request.form.to_dict())
        company_col.replace_one({}, dto.to_dict(), upsert=True)
        flash("Company details saved successfully!", "success")
        return redirect(url_for("inventory.company"))
    return render_template("company.html", company=existing)


# ─── STOCK ────────────────────────────────────────────────────────────────────
@inventory_bp.route("/stock")
@login_required
@permission_required("stock.view")
def stock_overview():
    stock_items = list(stock_col.find({}, {"_id": 0}))
    enriched = []
    for s in stock_items:
        product = products_col.find_one({"product_id": s.get("product_id")}, {"_id": 0}) or {}
        enriched.append({
            "product_id": s.get("product_id", ""),
            "product_name": product.get("name", s.get("product_id", "")),
            "warehouse": s.get("warehouse", "Main Warehouse"),
            "quantity": s.get("quantity", 0),
            "min_stock": product.get("min_stock", 0),
            "uom": product.get("uom", ""),
            "low_stock": s.get("quantity", 0) < product.get("min_stock", 0)
        })
    return render_template("stock.html", stock_items=enriched)


# ─── GOODS RECEIPT ────────────────────────────────────────────────────────────
@inventory_bp.route("/gr", methods=["GET", "POST"])
@login_required
@permission_required("gr.view")
def goods_receipt():
    open_pos = list(purchase_orders_col.find(
        {"status": {"$in": ["OPEN", "PARTIAL"]}}, {"_id": 0}
    ).sort("created_at", -1))

    selected_po = None
    po_id = request.args.get("po_id") or request.form.get("po_id")
    if po_id:
        selected_po = purchase_orders_col.find_one({"po_id": po_id}, {"_id": 0})

    if request.method == "POST" and request.form.get("action") == "receive":
        from auth import has_permission
        if not has_permission("gr.post"):
            flash("You don't have permission to post goods receipts.", "danger")
            return redirect(url_for("inventory.goods_receipt"))
        po = purchase_orders_col.find_one({"po_id": po_id}, {"_id": 0})
        if not po:
            flash("PO not found.", "danger")
            return redirect(url_for("inventory.goods_receipt"))

        errors = []
        receipts = []
        line_items = po.get("line_items", [])

        for item in line_items:
            ln = item.get("line_no")
            recv_key = f"recv_{ln}"
            recv_qty = float(request.form.get(recv_key, 0) or 0)
            pending = float(item.get("quantity", 0)) - float(item.get("received_qty", 0))

            if recv_qty < 0:
                errors.append(f"Line {ln}: Negative quantity not allowed.")
            elif recv_qty > pending:
                errors.append(f"Line {ln}: Cannot receive more than pending qty ({pending}).")
            elif recv_qty > 0:
                receipts.append({"line_no": ln, "product_id": item.get("product_id"), "recv_qty": recv_qty,
                                 "uom": item.get("uom", "")})

        if errors:
            for e in errors:
                flash(e, "danger")
            return redirect(url_for("inventory.goods_receipt", po_id=po_id))

        if not receipts:
            flash("No quantities entered.", "warning")
            return redirect(url_for("inventory.goods_receipt", po_id=po_id))

        # Update PO line items
        updated_items = list(line_items)
        for r in receipts:
            for item in updated_items:
                if item["line_no"] == r["line_no"]:
                    item["received_qty"] = float(item.get("received_qty", 0)) + r["recv_qty"]

        # Determine new status
        all_received = all(
            float(i.get("received_qty", 0)) >= float(i.get("quantity", 0))
            for i in updated_items
        )
        any_received = any(float(i.get("received_qty", 0)) > 0 for i in updated_items)
        new_status = "RECEIVED" if all_received else ("PARTIAL" if any_received else "OPEN")

        purchase_orders_col.update_one(
            {"po_id": po_id},
            {"$set": {"line_items": updated_items, "status": new_status}}
        )

        # Update stock & transactions
        for r in receipts:
            stock_col.update_one(
                {"product_id": r["product_id"], "warehouse": "Main Warehouse"},
                {"$inc": {"quantity": r["recv_qty"]}},
                upsert=True
            )
            transactions_col.insert_one({
                "type": "GR",
                "po_id": po_id,
                "product_id": r["product_id"],
                "quantity": r["recv_qty"],
                "uom": r["uom"],
                "warehouse": "Main Warehouse",
                "timestamp": datetime.utcnow(),
                "notes": f"Goods Receipt for PO {po_id}"
            })

        flash(f"Goods Receipt posted! PO status: {new_status}", "success")
        return redirect(url_for("purchase_order.view_po", po_id=po_id))

    return render_template("goods_receipt_po.html",
                           open_pos=open_pos, selected_po=selected_po)


# ─── GR HISTORY ───────────────────────────────────────────────────────────────
@inventory_bp.route("/gr/history")
@login_required
@permission_required("gr.history")
def gr_history():
    txns = list(transactions_col.find({"type": "GR"}, {"_id": 0}).sort("timestamp", -1))
    enriched = []
    for t in txns:
        product = products_col.find_one({"product_id": t.get("product_id")}, {"_id": 0}) or {}
        t["product_name"] = product.get("name", t.get("product_id", ""))
        enriched.append(t)
    return render_template("goods_receipt_history.html", transactions=enriched)


# ─── GOODS ISSUE ─────────────────────────────────────────────────────────────
@inventory_bp.route("/gi", methods=["GET", "POST"])
@login_required
@permission_required("gi.view")
def goods_issue():
    products = list(products_col.find({}, {"_id": 0}))

    if request.method == "POST":
        from auth import has_permission
        if not has_permission("gi.post"):
            flash("You don't have permission to post goods issues.", "danger")
            return redirect(url_for("inventory.goods_issue"))
        product_id = request.form.get("product_id", "").strip()
        issue_qty = float(request.form.get("quantity", 0) or 0)
        reason = request.form.get("reason", "")

        if not product_id or issue_qty <= 0:
            flash("Please select a product and enter a valid quantity.", "danger")
            return redirect(url_for("inventory.goods_issue"))

        stock_doc = stock_col.find_one({"product_id": product_id, "warehouse": "Main Warehouse"})
        available = float(stock_doc.get("quantity", 0)) if stock_doc else 0

        if issue_qty > available:
            flash(f"Insufficient stock! Available: {available}", "danger")
            return redirect(url_for("inventory.goods_issue"))

        stock_col.update_one(
            {"product_id": product_id, "warehouse": "Main Warehouse"},
            {"$inc": {"quantity": -issue_qty}}
        )
        transactions_col.insert_one({
            "type": "GI",
            "product_id": product_id,
            "quantity": issue_qty,
            "warehouse": "Main Warehouse",
            "timestamp": datetime.utcnow(),
            "notes": reason
        })

        flash(f"Goods Issue of {issue_qty} units posted successfully!", "success")
        return redirect(url_for("inventory.goods_issue"))

    # Enrich products with stock
    stock_map = {s["product_id"]: s.get("quantity", 0) for s in stock_col.find({}, {"_id": 0})}
    enriched_products = []
    for p in products:
        p["available_stock"] = stock_map.get(p["product_id"], 0)
        enriched_products.append(p)

    gi_txns = list(transactions_col.find({"type": "GI"}, {"_id": 0}).sort("timestamp", -1).limit(20))
    for t in gi_txns:
        prod = products_col.find_one({"product_id": t.get("product_id")}, {"_id": 0}) or {}
        t["product_name"] = prod.get("name", t.get("product_id", ""))

    return render_template("goods_issue.html", products=enriched_products, transactions=gi_txns)
