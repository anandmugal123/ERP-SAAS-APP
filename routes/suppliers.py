from flask import Blueprint, render_template, request, redirect, url_for, flash
from db import suppliers_col, get_next_supplier_id
from dto.dtos import SupplierDTO
from auth import login_required, permission_required

suppliers_bp = Blueprint("suppliers", __name__, url_prefix="/suppliers")


@suppliers_bp.route("/")
@login_required
@permission_required("suppliers.view")
def list_suppliers():
    suppliers = list(suppliers_col.find({}, {"_id": 0}))
    return render_template("suppliers_list.html", suppliers=suppliers)


@suppliers_bp.route("/create", methods=["GET", "POST"])
@login_required
@permission_required("suppliers.create")
def create_supplier():
    if request.method == "POST":
        data = request.form.to_dict()
        data["supplier_id"] = get_next_supplier_id()
        dto = SupplierDTO(data)
        suppliers_col.insert_one(dto.to_dict())
        flash(f"Supplier {dto.name} created successfully!", "success")
        return redirect(url_for("suppliers.list_suppliers"))
    return render_template("supplier_create.html")


@suppliers_bp.route("/<supplier_id>")
@login_required
@permission_required("suppliers.view")
def view_supplier(supplier_id):
    supplier = suppliers_col.find_one({"supplier_id": supplier_id}, {"_id": 0})
    if not supplier:
        flash("Supplier not found.", "danger")
        return redirect(url_for("suppliers.list_suppliers"))
    return render_template("supplier_view.html", supplier=supplier)
