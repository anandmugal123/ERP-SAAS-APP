from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from datetime import datetime
from db import customers_col, sales_orders_col, sales_invoices_col, products_col, get_next_customer_id
from auth import login_required, permission_required

cust_bp = Blueprint("customers", __name__, url_prefix="/customers")

@cust_bp.route("/")
@login_required
@permission_required("customers.view")
def list_customers():
    customers = list(customers_col.find({}, {"_id": 0}).sort("created_at", -1))
    return render_template("customers/list.html", customers=customers)

@cust_bp.route("/create", methods=["GET", "POST"])
@login_required
@permission_required("customers.create")
def create_customer():
    if request.method == "POST":
        f = request.form
        doc = {
            "customer_id": get_next_customer_id(),
            "name":        f.get("name", "").strip(),
            "email":       f.get("email", "").strip(),
            "phone":       f.get("phone", "").strip(),
            "address":     f.get("address", "").strip(),
            "gstin":       f.get("gstin", "").strip(),
            "credit_limit": float(f.get("credit_limit") or 0),
            "payment_terms": f.get("payment_terms", "30"),
            "created_by":  session.get("username"),
            "created_at":  datetime.utcnow(),
            "is_active":   True,
        }
        customers_col.insert_one(doc)
        flash(f"Customer {doc['customer_id']} created.", "success")
        return redirect(url_for("customers.list_customers"))
    return render_template("customers/form.html", customer={}, edit=False)

@cust_bp.route("/<customer_id>/edit", methods=["GET", "POST"])
@login_required
@permission_required("customers.edit")
def edit_customer(customer_id):
    c = customers_col.find_one({"customer_id": customer_id}, {"_id": 0})
    if not c:
        flash("Customer not found.", "danger")
        return redirect(url_for("customers.list_customers"))
    if request.method == "POST":
        f = request.form
        customers_col.update_one({"customer_id": customer_id}, {"$set": {
            "name":         f.get("name", "").strip(),
            "email":        f.get("email", "").strip(),
            "phone":        f.get("phone", "").strip(),
            "address":      f.get("address", "").strip(),
            "gstin":        f.get("gstin", "").strip(),
            "credit_limit": float(f.get("credit_limit") or 0),
            "payment_terms": f.get("payment_terms", "30"),
            "updated_at":   datetime.utcnow(),
        }})
        flash("Customer updated.", "success")
        return redirect(url_for("customers.list_customers"))
    return render_template("customers/form.html", customer=c, edit=True)

@cust_bp.route("/<customer_id>")
@login_required
@permission_required("customers.view")
def view_customer(customer_id):
    c = customers_col.find_one({"customer_id": customer_id}, {"_id": 0})
    if not c:
        flash("Customer not found.", "danger")
        return redirect(url_for("customers.list_customers"))
    orders   = list(sales_orders_col.find({"customer_id": customer_id}, {"_id": 0}).sort("created_at", -1).limit(10))
    invoices = list(sales_invoices_col.find({"customer_id": customer_id}, {"_id": 0}).sort("created_at", -1).limit(10))
    return render_template("customers/view.html", customer=c, orders=orders, invoices=invoices)
