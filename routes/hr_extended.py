"""
routes/hr_extended.py
=====================
Phase 4 — HR Completeness:
  - Attendance tracking (daily in/out, monthly summary)
  - Leave management (types, accrual, approval workflow)
  - Loan & advance management against salary
  - Form 16 / Payslip PDF generation
  - Appraisal / performance review cycle
"""

from flask import (Blueprint, request, redirect, url_for, flash,
                   render_template, session, send_file)
from datetime import datetime, timedelta, date
from auth import login_required, permission_required
from db import (db, get_next_sequence, employees_col,
                payroll_col, company_col)
import io

hr_ext_bp = Blueprint("hr_ext", __name__, url_prefix="/hr")

attendance_col   = db["attendance"]
leave_types_col  = db["leave_types"]
leave_apps_col   = db["leave_applications"]
leave_balance_col= db["leave_balances"]
loans_col        = db["employee_loans"]
appraisal_col    = db["appraisals"]


# ══════════════════════════════════════════════════════════════════
# ATTENDANCE TRACKING
# ══════════════════════════════════════════════════════════════════

@hr_ext_bp.route("/attendance")
@login_required
@permission_required("hr.view")
def attendance_list():
    month = request.args.get("month", datetime.utcnow().strftime("%Y-%m"))
    emp_id= request.args.get("emp_id", "")

    query = {"month": month}
    if emp_id:
        query["emp_id"] = emp_id

    records = list(attendance_col.find(query, {"_id": 0}).sort("date", 1))
    employees= list(employees_col.find({"status": "Active"}, {"_id": 0,
                    "emp_id": 1, "name": 1, "department": 1}))
    return render_template("hr/attendance_list.html",
                           records=records, employees=employees,
                           month=month, emp_id=emp_id)


@hr_ext_bp.route("/attendance/mark", methods=["GET", "POST"])
@login_required
@permission_required("hr.edit")
def mark_attendance():
    employees = list(employees_col.find(
        {"status": "Active"}, {"_id": 0, "emp_id": 1, "name": 1, "department": 1}
    ).sort("name", 1))

    if request.method == "POST":
        att_date = request.form.get("date", date.today().isoformat())
        month    = att_date[:7]
        records  = 0

        for emp in employees:
            eid    = emp["emp_id"]
            status = request.form.get(f"status_{eid}", "")
            if not status:
                continue
            in_time = request.form.get(f"in_{eid}", "")
            out_time= request.form.get(f"out_{eid}", "")

            # Compute hours
            hours = 0
            if in_time and out_time:
                try:
                    t_in  = datetime.strptime(f"{att_date} {in_time}", "%Y-%m-%d %H:%M")
                    t_out = datetime.strptime(f"{att_date} {out_time}", "%Y-%m-%d %H:%M")
                    hours = round((t_out - t_in).seconds / 3600, 2)
                except Exception:
                    pass

            attendance_col.update_one(
                {"emp_id": eid, "date": att_date},
                {"$set": {
                    "emp_id":    eid,
                    "emp_name":  emp["name"],
                    "date":      att_date,
                    "month":     month,
                    "status":    status,  # P/A/H/L/HD
                    "in_time":   in_time,
                    "out_time":  out_time,
                    "hours":     hours,
                    "marked_by": session.get("username"),
                    "updated_at":datetime.utcnow(),
                }},
                upsert=True
            )
            records += 1

        flash(f"Attendance marked for {records} employees on {att_date}.", "success")
        return redirect(url_for("hr_ext.attendance_list",
                                month=att_date[:7]))

    today = date.today().isoformat()
    return render_template("hr/mark_attendance.html",
                           employees=employees, today=today)


@hr_ext_bp.route("/attendance/summary")
@login_required
@permission_required("hr.view")
def attendance_summary():
    month = request.args.get("month", datetime.utcnow().strftime("%Y-%m"))
    pipeline = [
        {"$match": {"month": month}},
        {"$group": {
            "_id": "$emp_id",
            "emp_name": {"$first": "$emp_name"},
            "present": {"$sum": {"$cond": [{"$eq": ["$status", "P"]}, 1, 0]}},
            "absent":  {"$sum": {"$cond": [{"$eq": ["$status", "A"]}, 1, 0]}},
            "half_day":{"$sum": {"$cond": [{"$eq": ["$status", "HD"]}, 1, 0]}},
            "leave":   {"$sum": {"$cond": [{"$eq": ["$status", "L"]}, 1, 0]}},
            "holiday": {"$sum": {"$cond": [{"$eq": ["$status", "H"]}, 1, 0]}},
            "total_hours": {"$sum": "$hours"},
        }}
    ]
    summary = list(attendance_col.aggregate(pipeline))
    summary.sort(key=lambda x: x.get("emp_name", ""))
    return render_template("hr/attendance_summary.html",
                           summary=summary, month=month)


# ══════════════════════════════════════════════════════════════════
# LEAVE MANAGEMENT
# ══════════════════════════════════════════════════════════════════

@hr_ext_bp.route("/leave-types")
@login_required
@permission_required("hr.view")
def leave_types():
    types = list(leave_types_col.find({}, {"_id": 0}).sort("name", 1))
    return render_template("hr/leave_types.html", types=types)


@hr_ext_bp.route("/leave-types/create", methods=["GET", "POST"])
@login_required
@permission_required("hr.create")
def create_leave_type():
    if request.method == "POST":
        f = request.form
        lt_id = f"LT{get_next_sequence('leave_type_id'):03d}"
        doc = {
            "lt_id":           lt_id,
            "name":            f.get("name", ""),
            "code":            f.get("code", "").upper(),
            "days_per_year":   float(f.get("days_per_year", 0)),
            "carry_forward":   f.get("carry_forward") == "on",
            "max_carry_forward":float(f.get("max_carry_forward", 0)),
            "paid":            f.get("paid") == "on",
            "requires_approval":True,
            "description":     f.get("description", ""),
            "is_active":       True,
            "created_at":      datetime.utcnow(),
        }
        leave_types_col.insert_one(doc)

        # Initialise balance for all active employees
        for emp in employees_col.find({"status": "Active"}, {"emp_id": 1, "_id": 0}):
            leave_balance_col.update_one(
                {"emp_id": emp["emp_id"], "lt_id": lt_id,
                 "year": datetime.utcnow().year},
                {"$setOnInsert": {
                    "emp_id":    emp["emp_id"],
                    "lt_id":     lt_id,
                    "lt_name":   doc["name"],
                    "year":      datetime.utcnow().year,
                    "entitled":  doc["days_per_year"],
                    "taken":     0,
                    "balance":   doc["days_per_year"],
                }},
                upsert=True
            )

        flash(f"Leave type {doc['name']} ({lt_id}) created.", "success")
        return redirect(url_for("hr_ext.leave_types"))

    return render_template("hr/leave_type_form.html")


@hr_ext_bp.route("/leave-applications")
@login_required
@permission_required("hr.view")
def leave_applications():
    status = request.args.get("status", "")
    query  = {}
    if status:
        query["status"] = status
    # Non-admins see only their own
    if not session.get("role") in ["admin", "hr"]:
        query["applied_by"] = session.get("username")

    apps = list(leave_apps_col.find(query, {"_id": 0}).sort("created_at", -1))
    return render_template("hr/leave_applications.html",
                           apps=apps, status=status)


@hr_ext_bp.route("/leave-applications/apply", methods=["GET", "POST"])
@login_required
def apply_leave():
    emp = employees_col.find_one({"username": session.get("username")}, {"_id": 0})
    if not emp:
        emp = employees_col.find_one({}, {"_id": 0, "emp_id": 1, "name": 1})

    leave_types = list(leave_types_col.find({"is_active": True}, {"_id": 0}))

    if request.method == "POST":
        f       = request.form
        la_id   = f"LA{get_next_sequence('leave_app_id'):05d}"
        lt_id   = f.get("lt_id", "")
        lt      = leave_types_col.find_one({"lt_id": lt_id}, {"_id": 0}) or {}
        from_dt = f.get("from_date", "")
        to_dt   = f.get("to_date", "")
        emp_id  = f.get("emp_id", emp.get("emp_id", "") if emp else "")
        emp_doc = employees_col.find_one({"emp_id": emp_id}, {"_id": 0}) or {}

        # Calculate days
        try:
            fd = datetime.strptime(from_dt, "%Y-%m-%d")
            td = datetime.strptime(to_dt,   "%Y-%m-%d")
            days = (td - fd).days + 1
        except Exception:
            days = 1

        doc = {
            "la_id":       la_id,
            "emp_id":      emp_id,
            "emp_name":    emp_doc.get("name", ""),
            "lt_id":       lt_id,
            "lt_name":     lt.get("name", ""),
            "from_date":   from_dt,
            "to_date":     to_dt,
            "days":        days,
            "reason":      f.get("reason", ""),
            "status":      "PENDING",  # PENDING/APPROVED/REJECTED
            "applied_by":  session.get("username"),
            "created_at":  datetime.utcnow(),
        }
        leave_apps_col.insert_one(doc)
        flash(f"Leave application {la_id} submitted for {days} day(s).", "success")
        return redirect(url_for("hr_ext.leave_applications"))

    all_emps = list(employees_col.find({"status": "Active"}, {"_id": 0,
               "emp_id": 1, "name": 1})) if session.get("role") == "admin" else []
    return render_template("hr/leave_apply.html",
                           leave_types=leave_types, emp=emp,
                           all_emps=all_emps)


@hr_ext_bp.route("/leave-applications/<la_id>/decide", methods=["POST"])
@login_required
@permission_required("hr.edit")
def decide_leave(la_id):
    decision = request.form.get("decision", "").upper()
    comment  = request.form.get("comment", "")
    app      = leave_apps_col.find_one({"la_id": la_id}, {"_id": 0})
    if not app:
        flash("Application not found.", "danger")
        return redirect(url_for("hr_ext.leave_applications"))

    leave_apps_col.update_one(
        {"la_id": la_id},
        {"$set": {
            "status":     decision,
            "comment":    comment,
            "decided_by": session.get("username"),
            "decided_at": datetime.utcnow(),
        }}
    )

    # If approved — deduct leave balance
    if decision == "APPROVED":
        leave_balance_col.update_one(
            {"emp_id": app["emp_id"], "lt_id": app["lt_id"],
             "year": datetime.utcnow().year},
            {"$inc": {"taken": app["days"], "balance": -app["days"]}}
        )

    flash(f"Leave application {la_id} {decision.lower()}.", "success")
    return redirect(url_for("hr_ext.leave_applications"))


@hr_ext_bp.route("/leave-balance")
@login_required
@permission_required("hr.view")
def leave_balance():
    year = int(request.args.get("year", datetime.utcnow().year))
    emp_id = request.args.get("emp_id", "")
    query = {"year": year}
    if emp_id:
        query["emp_id"] = emp_id
    balances  = list(leave_balance_col.find(query, {"_id": 0}))
    employees = list(employees_col.find({"status": "Active"}, {"_id": 0,
                "emp_id": 1, "name": 1}))
    return render_template("hr/leave_balance.html",
                           balances=balances, employees=employees,
                           year=year, emp_id=emp_id)


# ══════════════════════════════════════════════════════════════════
# EMPLOYEE LOANS & ADVANCES
# ══════════════════════════════════════════════════════════════════

@hr_ext_bp.route("/loans")
@login_required
@permission_required("hr.view")
def loan_list():
    loans = list(loans_col.find({}, {"_id": 0}).sort("created_at", -1))
    return render_template("hr/loan_list.html", loans=loans)


@hr_ext_bp.route("/loans/create", methods=["GET", "POST"])
@login_required
@permission_required("hr.create")
def create_loan():
    employees = list(employees_col.find({"status": "Active"}, {"_id": 0,
                "emp_id": 1, "name": 1, "department": 1}).sort("name", 1))

    if request.method == "POST":
        f       = request.form
        loan_id = f"LN{get_next_sequence('loan_id'):05d}"
        emp_id  = f.get("emp_id", "")
        emp     = employees_col.find_one({"emp_id": emp_id}, {"_id": 0}) or {}
        amount  = float(f.get("amount", 0))
        months  = int(f.get("repayment_months", 1))
        emi     = round(amount / months, 2) if months > 0 else amount

        doc = {
            "loan_id":          loan_id,
            "emp_id":           emp_id,
            "emp_name":         emp.get("name", ""),
            "loan_type":        f.get("loan_type", "Salary Advance"),
            "amount":           amount,
            "disbursed_date":   f.get("disbursed_date", ""),
            "repayment_months": months,
            "emi":              emi,
            "outstanding":      amount,
            "status":           "ACTIVE",
            "reason":           f.get("reason", ""),
            "repayments":       [],
            "approved_by":      session.get("username"),
            "created_at":       datetime.utcnow(),
        }
        loans_col.insert_one(doc)
        flash(f"Loan {loan_id} of ₹{amount:,.0f} disbursed to {emp.get('name','')}. EMI: ₹{emi:,.0f}/month.", "success")
        return redirect(url_for("hr_ext.loan_list"))

    return render_template("hr/loan_form.html", employees=employees)


@hr_ext_bp.route("/loans/<loan_id>/repay", methods=["POST"])
@login_required
@permission_required("hr.edit")
def record_repayment(loan_id):
    loan   = loans_col.find_one({"loan_id": loan_id}, {"_id": 0})
    if not loan:
        flash("Loan not found.", "danger")
        return redirect(url_for("hr_ext.loan_list"))

    amount = float(request.form.get("amount", 0))
    month  = request.form.get("month", "")

    repayment = {
        "month":      month,
        "amount":     amount,
        "recorded_at":datetime.utcnow(),
        "by":         session.get("username"),
    }
    new_outstanding = max(0, loan.get("outstanding", 0) - amount)
    new_status = "CLOSED" if new_outstanding == 0 else "ACTIVE"

    loans_col.update_one(
        {"loan_id": loan_id},
        {
            "$push": {"repayments": repayment},
            "$set":  {"outstanding": new_outstanding, "status": new_status}
        }
    )
    flash(f"Repayment of ₹{amount:,.0f} recorded. Outstanding: ₹{new_outstanding:,.0f}.", "success")
    return redirect(url_for("hr_ext.loan_list"))


# ══════════════════════════════════════════════════════════════════
# PAYSLIP PDF
# ══════════════════════════════════════════════════════════════════

@hr_ext_bp.route("/payslip/<emp_id>/<month>/pdf")
@login_required
@permission_required("payroll.view")
def payslip_pdf(emp_id, month):
    """Generate individual payslip PDF."""
    payslip = payroll_col.find_one({"emp_id": emp_id, "month": month}, {"_id": 0})
    if not payslip:
        flash("Payslip not found.", "danger")
        return redirect(url_for("hr.payroll_history"))

    emp     = employees_col.find_one({"emp_id": emp_id}, {"_id": 0}) or {}
    company = company_col.find_one({}, {"_id": 0}) or {}

    pdf_bytes = _generate_payslip_pdf(payslip, emp, company, month)
    return send_file(
        io.BytesIO(pdf_bytes),
        mimetype="application/pdf",
        as_attachment=False,
        download_name=f"Payslip_{emp_id}_{month}.pdf",
    )


def _generate_payslip_pdf(payslip: dict, emp: dict, company: dict, month: str) -> bytes:
    """Generate payslip PDF using ReportLab."""
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                     Paragraph, Spacer, HRFlowable)

    NAVY  = colors.HexColor("#1F4E79")
    BLUE  = colors.HexColor("#2E75B6")
    GREY  = colors.HexColor("#595959")
    LTGREY= colors.HexColor("#F2F2F2")
    WHITE = colors.white
    GREEN = colors.HexColor("#1D9E75")

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4,
                            leftMargin=15*mm, rightMargin=15*mm,
                            topMargin=12*mm, bottomMargin=12*mm)
    W = A4[0] - 30*mm

    def sty(name, **kw):
        return ParagraphStyle(name, **{"fontName": "Helvetica", "fontSize": 9, "leading": 13, **kw})

    story = []

    # Header
    hdr = Table([[
        Paragraph(f"<font size=16 color='#1F4E79'><b>{company.get('name','')}</b></font><br/>"
                  f"<font size=8 color='#595959'>{company.get('address','')}</font>", sty("h")),
        Paragraph(f"<font size=18 color='#2E75B6'><b>PAYSLIP</b></font><br/>"
                  f"<font size=9 color='#595959'>{month}</font>",
                  sty("hr", alignment=2)),
    ]], colWidths=[W*0.6, W*0.4])
    hdr.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"TOP")]))
    story += [hdr, HRFlowable(width=W, thickness=2, color=NAVY, spaceBefore=4, spaceAfter=6)]

    # Employee details
    emp_data = [
        ["Employee Name", emp.get("name",""), "Employee ID", emp.get("emp_id","")],
        ["Designation",   emp.get("designation",""), "Department", emp.get("department","")],
        ["Bank A/c",      emp.get("bank_account",""), "PAN",       emp.get("pan_number","")],
        ["PF A/c",        emp.get("pf_account",""), "UAN",         emp.get("uan","")],
    ]
    etbl = Table(emp_data, colWidths=[W*0.18, W*0.32, W*0.18, W*0.32])
    etbl.setStyle(TableStyle([
        ("FONTNAME", (0,0),(0,-1), "Helvetica-Bold"),
        ("FONTNAME", (2,0),(2,-1), "Helvetica-Bold"),
        ("FONTSIZE", (0,0),(-1,-1), 8.5),
        ("BACKGROUND", (0,0),(-1,-1), LTGREY),
        ("TOPPADDING", (0,0),(-1,-1), 4),
        ("BOTTOMPADDING", (0,0),(-1,-1), 4),
        ("LEFTPADDING", (0,0),(-1,-1), 6),
        ("GRID", (0,0),(-1,-1), 0.3, colors.white),
    ]))
    story += [etbl, Spacer(1, 4*mm)]

    # Earnings & Deductions
    gross   = payslip.get("gross_salary", 0)
    basic   = payslip.get("basic_salary", 0)
    hra     = payslip.get("hra", 0)
    allow   = payslip.get("allowances", 0)
    pf      = payslip.get("pf", 0)
    esi     = payslip.get("esi", 0)
    tds     = payslip.get("tds", 0)
    net     = payslip.get("net_salary", 0)

    # Loan deductions
    loan_ded = payslip.get("loan_deduction", 0)
    total_ded= pf + esi + tds + loan_ded

    earn_ded = [
        [Paragraph("<b>Earnings</b>", sty("eh", fontSize=9, textColor=WHITE)),
         Paragraph("<b>Amount (₹)</b>", sty("ea", fontSize=9, textColor=WHITE, alignment=2)),
         Paragraph("<b>Deductions</b>", sty("dh", fontSize=9, textColor=WHITE)),
         Paragraph("<b>Amount (₹)</b>", sty("da", fontSize=9, textColor=WHITE, alignment=2))],
        ["Basic Salary",          f"{basic:,.2f}",   "Provident Fund",       f"{pf:,.2f}"],
        ["HRA",                   f"{hra:,.2f}",     "ESI",                  f"{esi:,.2f}"],
        ["Allowances",            f"{allow:,.2f}",   "TDS",                  f"{tds:,.2f}"],
        ["",                      "",                 "Loan/Advance",         f"{loan_ded:,.2f}"],
        [Paragraph("<b>Gross</b>",sty("g",fontSize=9)),
         Paragraph(f"<b>{gross:,.2f}</b>",sty("gv",fontSize=9,alignment=2)),
         Paragraph("<b>Total Deductions</b>",sty("td",fontSize=9)),
         Paragraph(f"<b>{total_ded:,.2f}</b>",sty("tdv",fontSize=9,alignment=2))],
    ]
    edtbl = Table(earn_ded, colWidths=[W*0.28, W*0.22, W*0.28, W*0.22])
    edtbl.setStyle(TableStyle([
        ("BACKGROUND", (0,0),(-1,0), NAVY),
        ("BACKGROUND", (0,-1),(-1,-1), LTGREY),
        ("FONTNAME",   (0,-1),(-1,-1), "Helvetica-Bold"),
        ("ALIGN",      (1,0),(-1,-1), "RIGHT"),
        ("FONTSIZE",   (0,0),(-1,-1), 8.5),
        ("TOPPADDING", (0,0),(-1,-1), 4),
        ("BOTTOMPADDING",(0,0),(-1,-1), 4),
        ("LEFTPADDING",  (0,0),(-1,-1), 6),
        ("RIGHTPADDING", (0,0),(-1,-1), 6),
        ("GRID",       (0,0),(-1,-1), 0.3, colors.HexColor("#CCCCCC")),
        ("LINEAFTER",  (1,0),(1,-1), 0.5, colors.HexColor("#999999")),
    ]))
    story += [edtbl, Spacer(1, 4*mm)]

    # Net Pay
    net_tbl = Table([[
        Paragraph(f"<b>NET PAY</b>", sty("np", fontSize=13, textColor=WHITE)),
        Paragraph(f"<b>₹ {net:,.2f}</b>", sty("npv", fontSize=14, textColor=WHITE, alignment=2)),
    ]], colWidths=[W*0.5, W*0.5])
    net_tbl.setStyle(TableStyle([
        ("BACKGROUND", (0,0),(-1,-1), GREEN),
        ("TOPPADDING",    (0,0),(-1,-1), 8),
        ("BOTTOMPADDING", (0,0),(-1,-1), 8),
        ("LEFTPADDING",   (0,0),(-1,-1), 10),
        ("RIGHTPADDING",  (0,0),(-1,-1), 10),
    ]))
    story += [net_tbl, Spacer(1, 4*mm)]
    story.append(HRFlowable(width=W, thickness=0.5, color=GREY, spaceAfter=4))
    story.append(Paragraph(
        "This is a system-generated payslip. For queries contact HR.",
        sty("ft", fontSize=7, textColor=GREY, alignment=1)
    ))

    doc.build(story)
    return buf.getvalue()


# ══════════════════════════════════════════════════════════════════
# PERFORMANCE APPRAISAL
# ══════════════════════════════════════════════════════════════════

@hr_ext_bp.route("/appraisals")
@login_required
@permission_required("hr.view")
def appraisal_list():
    appraisals = list(appraisal_col.find({}, {"_id": 0}).sort("created_at", -1))
    return render_template("hr/appraisal_list.html", appraisals=appraisals)


@hr_ext_bp.route("/appraisals/create", methods=["GET", "POST"])
@login_required
@permission_required("hr.create")
def create_appraisal():
    employees = list(employees_col.find({"status": "Active"}, {"_id": 0,
                "emp_id": 1, "name": 1, "designation": 1, "department": 1}))
    current_year = datetime.utcnow().year

    if request.method == "POST":
        f      = request.form
        apr_id = f"APR{get_next_sequence('appraisal_id'):05d}"
        emp_id = f.get("emp_id", "")
        emp    = employees_col.find_one({"emp_id": emp_id}, {"_id": 0}) or {}

        # Rating criteria (1-5 scale)
        criteria = {
            "quality_of_work":      int(f.get("quality_of_work", 3)),
            "productivity":         int(f.get("productivity", 3)),
            "communication":        int(f.get("communication", 3)),
            "teamwork":             int(f.get("teamwork", 3)),
            "attendance":           int(f.get("attendance", 3)),
            "initiative":           int(f.get("initiative", 3)),
        }
        overall = round(sum(criteria.values()) / len(criteria), 1)

        doc = {
            "apr_id":           apr_id,
            "emp_id":           emp_id,
            "emp_name":         emp.get("name", ""),
            "department":       emp.get("department", ""),
            "designation":      emp.get("designation", ""),
            "period":           f.get("period", str(current_year)),
            "criteria":         criteria,
            "overall_rating":   overall,
            "rating_label":     _rating_label(overall),
            "strengths":        f.get("strengths", ""),
            "improvements":     f.get("improvements", ""),
            "goals_next_period":f.get("goals_next_period", ""),
            "increment_percent":float(f.get("increment_percent", 0)),
            "appraised_by":     session.get("username"),
            "status":           "DRAFT",
            "created_at":       datetime.utcnow(),
        }
        appraisal_col.insert_one(doc)
        flash(f"Appraisal {apr_id} created for {emp.get('name','')} — Rating: {overall}/5 ({doc['rating_label']}).", "success")
        return redirect(url_for("hr_ext.appraisal_list"))

    return render_template("hr/appraisal_form.html",
                           employees=employees, current_year=current_year)


def _rating_label(rating: float) -> str:
    if rating >= 4.5:   return "Outstanding"
    elif rating >= 3.5: return "Exceeds Expectations"
    elif rating >= 2.5: return "Meets Expectations"
    elif rating >= 1.5: return "Below Expectations"
    else:               return "Unsatisfactory"
