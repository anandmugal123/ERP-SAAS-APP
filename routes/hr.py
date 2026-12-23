from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from datetime import datetime
from db import employees_col, attendance_col, payroll_col, get_next_emp_id
from auth import login_required, permission_required

hr_bp = Blueprint("hr", __name__, url_prefix="/hr")

DEPARTMENTS = ["Finance","Procurement","Warehouse","HR","Sales","IT","Management","Operations"]


@hr_bp.route("/employees")
@login_required
@permission_required("hr.view")
def list_employees():
    employees = list(employees_col.find({}, {"_id": 0}).sort("emp_id", 1))
    return render_template("hr/employee_list.html", employees=employees)


@hr_bp.route("/employees/create", methods=["GET", "POST"])
@login_required
@permission_required("hr.create")
def create_employee():
    if request.method == "POST":
        f = request.form
        emp_id = get_next_emp_id()
        doc = {
            "emp_id":        emp_id,
            "name":          f.get("name","").strip(),
            "email":         f.get("email","").strip(),
            "phone":         f.get("phone","").strip(),
            "department":    f.get("department",""),
            "designation":   f.get("designation","").strip(),
            "date_joined":   f.get("date_joined") or datetime.utcnow().strftime("%Y-%m-%d"),
            "basic_salary":  float(f.get("basic_salary",0) or 0),
            "hra":           float(f.get("hra",0) or 0),
            "allowances":    float(f.get("allowances",0) or 0),
            "pf_applicable": f.get("pf_applicable") == "on",
            "esi_applicable":f.get("esi_applicable") == "on",
            "pan_no":        f.get("pan_no","").strip(),
            "bank_account":  f.get("bank_account","").strip(),
            "bank_ifsc":     f.get("bank_ifsc","").strip(),
            "status":        "Active",
            "created_by":    session.get("username"),
            "created_at":    datetime.utcnow(),
        }
        employees_col.insert_one(doc)
        flash(f"Employee {emp_id} created.", "success")
        return redirect(url_for("hr.list_employees"))
    return render_template("hr/employee_form.html", emp={}, departments=DEPARTMENTS, edit=False)


@hr_bp.route("/employees/<emp_id>/edit", methods=["GET", "POST"])
@login_required
@permission_required("hr.edit")
def edit_employee(emp_id):
    emp = employees_col.find_one({"emp_id": emp_id}, {"_id": 0})
    if not emp:
        flash("Employee not found.", "danger")
        return redirect(url_for("hr.list_employees"))
    if request.method == "POST":
        f = request.form
        employees_col.update_one({"emp_id": emp_id}, {"$set": {
            "name":          f.get("name","").strip(),
            "email":         f.get("email","").strip(),
            "phone":         f.get("phone","").strip(),
            "department":    f.get("department",""),
            "designation":   f.get("designation","").strip(),
            "basic_salary":  float(f.get("basic_salary",0) or 0),
            "hra":           float(f.get("hra",0) or 0),
            "allowances":    float(f.get("allowances",0) or 0),
            "pf_applicable": f.get("pf_applicable") == "on",
            "esi_applicable":f.get("esi_applicable") == "on",
            "status":        f.get("status","Active"),
            "updated_at":    datetime.utcnow(),
        }})
        flash("Employee updated.", "success")
        return redirect(url_for("hr.list_employees"))
    return render_template("hr/employee_form.html", emp=emp, departments=DEPARTMENTS, edit=True)


@hr_bp.route("/employees/<emp_id>")
@login_required
@permission_required("hr.view")
def view_employee(emp_id):
    emp = employees_col.find_one({"emp_id": emp_id}, {"_id": 0})
    if not emp:
        flash("Employee not found.", "danger")
        return redirect(url_for("hr.list_employees"))
    payslips = list(payroll_col.find({"emp_id": emp_id}, {"_id": 0}).sort("month", -1).limit(12))
    return render_template("hr/employee_view.html", emp=emp, payslips=payslips)


@hr_bp.route("/payroll")
@login_required
@permission_required("payroll.view")
def payroll_list():
    months = list(payroll_col.aggregate([
        {"$group": {"_id": "$month", "count": {"$sum": 1}, "total_net": {"$sum": "$net_salary"}}},
        {"$sort": {"_id": -1}}, {"$limit": 24}
    ]))
    return render_template("hr/payroll_list.html", months=months)


@hr_bp.route("/payroll/process", methods=["GET", "POST"])
@login_required
@permission_required("payroll.process")
def process_payroll():
    if request.method == "POST":
        month = request.form.get("month")  # YYYY-MM
        if not month:
            flash("Select a month.", "danger")
            return redirect(url_for("hr.process_payroll"))

        existing = payroll_col.find_one({"month": month})
        if existing:
            flash(f"Payroll for {month} already processed.", "warning")
            return redirect(url_for("hr.payroll_list"))

        employees = list(employees_col.find({"status": "Active"}, {"_id": 0}))
        payslips = []
        for emp in employees:
            basic    = float(emp.get("basic_salary", 0))
            hra      = float(emp.get("hra", 0))
            allow    = float(emp.get("allowances", 0))
            gross    = basic + hra + allow
            pf       = round(basic * 0.12, 2) if emp.get("pf_applicable") else 0
            esi      = round(gross * 0.0175, 2) if emp.get("esi_applicable") and gross <= 21000 else 0
            tds      = round(max(0, (gross * 12 - 250000) / 12 * 0.05), 2) if gross * 12 > 250000 else 0
            deductions = round(pf + esi + tds, 2)
            net      = round(gross - deductions, 2)
            payslips.append({
                "emp_id": emp["emp_id"], "name": emp["name"],
                "department": emp.get("department",""),
                "month": month,
                "basic": basic, "hra": hra, "allowances": allow, "gross": gross,
                "pf": pf, "esi": esi, "tds": tds, "deductions": deductions, "net_salary": net,
                "status": "Processed", "processed_by": session.get("username"),
                "processed_at": datetime.utcnow(),
            })
        if payslips:
            payroll_col.insert_many(payslips)
        flash(f"Payroll processed for {len(payslips)} employees for {month}.", "success")
        return redirect(url_for("hr.payroll_list"))

    from datetime import date
    current_month = datetime.utcnow().strftime("%Y-%m")
    return render_template("hr/process_payroll.html", current_month=current_month)


@hr_bp.route("/payroll/<month>")
@login_required
@permission_required("payroll.view")
def payroll_month(month):
    payslips = list(payroll_col.find({"month": month}, {"_id": 0}).sort("name", 1))
    total_gross = sum(p.get("gross",0) for p in payslips)
    total_net   = sum(p.get("net_salary",0) for p in payslips)
    total_ded   = sum(p.get("deductions",0) for p in payslips)
    return render_template("hr/payroll_month.html", payslips=payslips, month=month,
                           total_gross=total_gross, total_net=total_net, total_ded=total_ded)
