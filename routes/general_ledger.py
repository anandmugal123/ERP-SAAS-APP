from flask import Blueprint, render_template, request, redirect, url_for, flash, session
from datetime import datetime
from db import gl_entries_col, chart_of_accounts_col, get_next_gl_id
from auth import login_required, permission_required

gl_bp = Blueprint("gl", __name__, url_prefix="/general-ledger")

DEFAULT_ACCOUNTS = [
    {"code":"1000","name":"Cash & Bank","type":"Asset","category":"Current Asset"},
    {"code":"1100","name":"Accounts Receivable","type":"Asset","category":"Current Asset"},
    {"code":"1200","name":"Inventory","type":"Asset","category":"Current Asset"},
    {"code":"1500","name":"Fixed Assets","type":"Asset","category":"Non-Current Asset"},
    {"code":"2000","name":"Accounts Payable","type":"Liability","category":"Current Liability"},
    {"code":"2100","name":"GST Payable","type":"Liability","category":"Current Liability"},
    {"code":"2200","name":"Salary Payable","type":"Liability","category":"Current Liability"},
    {"code":"3000","name":"Share Capital","type":"Equity","category":"Equity"},
    {"code":"3100","name":"Retained Earnings","type":"Equity","category":"Equity"},
    {"code":"4000","name":"Sales Revenue","type":"Income","category":"Revenue"},
    {"code":"4100","name":"Other Income","type":"Income","category":"Revenue"},
    {"code":"5000","name":"Cost of Goods Sold","type":"Expense","category":"COGS"},
    {"code":"5100","name":"Purchase Expenses","type":"Expense","category":"Operating"},
    {"code":"5200","name":"Salary Expense","type":"Expense","category":"Operating"},
    {"code":"5300","name":"Rent Expense","type":"Expense","category":"Operating"},
    {"code":"5400","name":"Utilities","type":"Expense","category":"Operating"},
    {"code":"5500","name":"Depreciation","type":"Expense","category":"Operating"},
    {"code":"5600","name":"Tax Expense","type":"Expense","category":"Tax"},
]


def ensure_coa():
    if chart_of_accounts_col.count_documents({}) == 0:
        for a in DEFAULT_ACCOUNTS:
            chart_of_accounts_col.update_one({"code": a["code"]}, {"$setOnInsert": a}, upsert=True)


@gl_bp.route("/")
@login_required
@permission_required("gl.view")
def journal():
    ensure_coa()
    entries = list(gl_entries_col.find({}, {"_id": 0}).sort("date", -1).limit(100))
    return render_template("gl/journal.html", entries=entries)


@gl_bp.route("/post", methods=["GET", "POST"])
@login_required
@permission_required("gl.post")
def post_entry():
    ensure_coa()
    accounts = list(chart_of_accounts_col.find({}, {"_id": 0}).sort("code", 1))
    if request.method == "POST":
        f = request.form
        debit_acc  = f.get("debit_account")
        credit_acc = f.get("credit_account")
        amount     = float(f.get("amount", 0) or 0)
        if not debit_acc or not credit_acc or amount <= 0:
            flash("All fields required and amount must be positive.", "danger")
            return render_template("gl/post_entry.html", accounts=accounts)
        gl_id = get_next_gl_id()
        gl_entries_col.insert_one({
            "gl_id":         gl_id,
            "date":          f.get("date") or datetime.utcnow().strftime("%Y-%m-%d"),
            "description":   f.get("description", "").strip(),
            "debit_account": debit_acc,
            "credit_account": credit_acc,
            "amount":        amount,
            "reference":     f.get("reference","").strip(),
            "posted_by":     session.get("username"),
            "created_at":    datetime.utcnow(),
        })
        flash(f"Journal entry {gl_id} posted.", "success")
        return redirect(url_for("gl.journal"))
    return render_template("gl/post_entry.html", accounts=accounts)


@gl_bp.route("/chart-of-accounts")
@login_required
@permission_required("gl.view")
def coa():
    ensure_coa()
    accounts = list(chart_of_accounts_col.find({}, {"_id": 0}).sort("code", 1))
    return render_template("gl/coa.html", accounts=accounts)


@gl_bp.route("/trial-balance")
@login_required
@permission_required("gl.view")
def trial_balance():
    ensure_coa()
    accounts = list(chart_of_accounts_col.find({}, {"_id": 0}).sort("code", 1))
    entries  = list(gl_entries_col.find({}, {"_id": 0}))
    balances = {}
    for acc in accounts:
        balances[acc["code"]] = {"debit": 0, "credit": 0, "account": acc}
    for e in entries:
        da = e.get("debit_account","")
        ca = e.get("credit_account","")
        amt = float(e.get("amount", 0))
        if da in balances: balances[da]["debit"] += amt
        if ca in balances: balances[ca]["credit"] += amt
    rows = list(balances.values())
    total_debit  = sum(r["debit"] for r in rows)
    total_credit = sum(r["credit"] for r in rows)
    return render_template("gl/trial_balance.html", rows=rows,
                           total_debit=total_debit, total_credit=total_credit)


@gl_bp.route("/profit-loss")
@login_required
@permission_required("gl.view")
def profit_loss():
    ensure_coa()
    accounts = {a["code"]: a for a in chart_of_accounts_col.find({}, {"_id": 0})}
    entries  = list(gl_entries_col.find({}, {"_id": 0}))
    income = {}
    expense = {}
    for e in entries:
        da  = e.get("debit_account","")
        ca  = e.get("credit_account","")
        amt = float(e.get("amount", 0))
        da_acc = accounts.get(da, {})
        ca_acc = accounts.get(ca, {})
        if ca_acc.get("type") == "Income":
            income[ca] = income.get(ca, {"account": ca_acc, "amount": 0})
            income[ca]["amount"] += amt
        if da_acc.get("type") == "Expense":
            expense[da] = expense.get(da, {"account": da_acc, "amount": 0})
            expense[da]["amount"] += amt
    total_income  = sum(v["amount"] for v in income.values())
    total_expense = sum(v["amount"] for v in expense.values())
    net_profit    = total_income - total_expense
    return render_template("gl/profit_loss.html",
                           income=list(income.values()),
                           expense=list(expense.values()),
                           total_income=total_income,
                           total_expense=total_expense,
                           net_profit=net_profit)
