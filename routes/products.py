from flask import Blueprint, render_template, request, redirect, url_for, flash
from db import products_col, get_next_product_id
from dto.dtos import ProductDTO
from auth import login_required, permission_required

products_bp = Blueprint("products", __name__, url_prefix="/products")


@products_bp.route("/")
@login_required
@permission_required("products.view")
def list_products():
    products = list(products_col.find({}, {"_id": 0}))
    return render_template("products_list.html", products=products)


@products_bp.route("/create", methods=["GET", "POST"])
@login_required
@permission_required("products.create")
def create_product():
    if request.method == "POST":
        data = request.form.to_dict()
        data["product_id"] = get_next_product_id()
        dto = ProductDTO(data)
        products_col.insert_one(dto.to_dict())
        flash(f"Product {dto.name} created successfully!", "success")
        return redirect(url_for("products.list_products"))
    return render_template("product_create.html")
