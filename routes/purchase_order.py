from flask import (
    Blueprint, render_template, request, redirect, url_for, flash, send_file, session
)
from db import (
    purchase_orders_col, suppliers_col, products_col, stock_col,
    transactions_col, get_next_po_id
)
from dto.dtos import PurchaseOrderDTO, POLineItemDTO
from utils.tax import calculate_tax
from utils.po_pdf import generate_po_pdf
from db import company_col
from auth import login_required, permission_required
from workflow import (
    trigger_approval_workflow, get_requests_for_document,
    get_document_approval_status
)
from routes.workflow_routes import notify_on_submission
import json
from datetime import datetime

po_bp = Blueprint("purchase_order", __name__, url_prefix="/purchase-orders")


@po_bp.route("/")
@login_required
@permission_required("po.view")
def list_po():
    pos = list(purchase_orders_col.find({}, {"_id": 0}).sort("created_at", -1))
    # Attach approval status to each PO
    for po in pos:
        po["approval_status"] = po.get("approval_status", "NONE")
    return render_template("po_list.html", pos=pos)


@po_bp.route("/create", methods=["GET", "POST"])
@login_required
@permission_required("po.create")
def create_po():
    suppliers = list(suppliers_col.find({}, {"_id": 0}))
    products  = list(products_col.find({}, {"_id": 0}))

    if request.method == "POST":
        form    = request.form.to_dict()
        po_dto  = PurchaseOrderDTO(form)
        po_dto.po_id = get_next_po_id()

        line_items_raw = []
        idx = 1
        while True:
            pid = form.get(f"line_{idx}_product_id")
            if not pid:
                break
            line_items_raw.append({
                "line_no":     idx,
                "product_id":  pid,
                "description": form.get(f"line_{idx}_description", ""),
                "uom":         form.get(f"line_{idx}_uom", ""),
                "quantity":    form.get(f"line_{idx}_quantity", 0),
                "unit_price":  form.get(f"line_{idx}_unit_price", 0),
                "received_qty": 0
            })
            idx += 1

        if not line_items_raw:
            flash("At least one line item is required.", "danger")
            return render_template("po_create.html", suppliers=suppliers, products=products)

        line_items = [POLineItemDTO(li).to_dict() for li in line_items_raw]
        subtotal   = round(sum(li["line_total"] for li in line_items), 2)
        tax_info   = calculate_tax(subtotal, po_dto.tax_type, po_dto.tax_rate)

        po_doc = po_dto.to_dict(line_items, subtotal, tax_info["tax_amount"], tax_info["gross_total"])
        po_doc["created_by"]      = session.get("username")
        po_doc["approval_status"] = "NONE"
        purchase_orders_col.insert_one(po_doc)

        # ── Trigger workflow ──
        approval_reqs = trigger_approval_workflow(
            "purchase_order", po_dto.po_id, po_doc, session.get("username")
        )
        if approval_reqs:
            purchase_orders_col.update_one(
                {"po_id": po_dto.po_id},
                {"$set": {"approval_status": "PENDING"}}
            )
            # Email approvers at level 1 for each triggered request
            for apr in approval_reqs:
                try:
                    notify_on_submission(apr)
                except Exception:
                    pass  # never block PO creation due to mail error
            flash(
                f"Purchase Order {po_dto.po_id} created and sent for approval "
                f"({len(approval_reqs)} approval workflow(s) triggered).",
                "warning"
            )
        else:
            flash(f"Purchase Order {po_dto.po_id} created successfully!", "success")

        return redirect(url_for("purchase_order.view_po", po_id=po_dto.po_id))

    return render_template("po_create.html", suppliers=suppliers, products=products)


@po_bp.route("/<po_id>")
@login_required
@permission_required("po.view")
def view_po(po_id):
    po = purchase_orders_col.find_one({"po_id": po_id}, {"_id": 0})
    if not po:
        flash("Purchase Order not found.", "danger")
        return redirect(url_for("purchase_order.list_po"))
    supplier = suppliers_col.find_one({"supplier_id": po.get("supplier_id", "")}, {"_id": 0}) or {}
    company  = company_col.find_one({}, {"_id": 0}) or {}

    # Approval context
    approval_reqs  = get_requests_for_document("purchase_order", po_id)
    approval_status = po.get("approval_status", "NONE")

    return render_template("po_view.html", po=po, supplier=supplier, company=company,
                           approval_reqs=approval_reqs, approval_status=approval_status)


@po_bp.route("/<po_id>/pdf")
@login_required
@permission_required("po.pdf")
def download_pdf(po_id):
    po = purchase_orders_col.find_one({"po_id": po_id}, {"_id": 0})
    if not po:
        flash("PO not found.", "danger")
        return redirect(url_for("purchase_order.list_po"))
    supplier  = suppliers_col.find_one({"supplier_id": po.get("supplier_id", "")}, {"_id": 0}) or {}
    company   = company_col.find_one({}, {"_id": 0}) or {}
    filepath, filename = generate_po_pdf(po, company, supplier)
    return send_file(filepath, as_attachment=True, download_name=filename, mimetype="application/pdf")
