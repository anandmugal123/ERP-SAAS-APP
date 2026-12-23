"""
routes/financials.py
====================
Phase 2 — Financial Controls
  - Budget management (department-wise allocation & tracking)
  - Cost centre / profit centre tagging
  - Credit limit enforcement
  - Bank reconciliation
  - TDS certificate (Form 16A)
  - Balance Sheet
  - Cash Flow Statement
"""

from flask import (Blueprint, request, redirect, url_for, flash,
                   render_template, session, jsonify)
from datetime import datetime, timedelta
from auth import login_required, permission_required
from db import (db, get_next_sequence, sales_orders_col, sales_invoices_col,
                customers_col, gl_entries_col, chart_of_accounts_col,
                employees_col, ap_invoices_col, ap_payments_col)

fin_bp = Blueprint("fin", __name__, url_prefix="/finance")

# Collections
budgets_col       = db["budgets"]
cost_centres_col  = db["cost_centres"]
bank_accounts_col = db["bank_accounts"]
bank_stmts_col    = db["bank_statements"]
recon_col         = db["bank_reconciliation"]


# ═══════════════════════════════════════════════════════════════════
# BUDGET MANAGEMENT
# ═══════════════════════════════════════════════════════════════════

@fin_bp.route("/budgets")
@login_required
@permission_required("gl.view")
def budget_list():
    budgets = list(budgets_col.find({}, {"_id": 0}).sort("fy", -1))
    return render_template("finance/budget_list.html", budgets=budgets)


@fin_bp.route("/budgets/create", methods=["GET", "POST"])
@login_required
@permission_required("gl.post")
def create_budget():
    if request.method == "POST":
        f  = request.form
        fy = f.get("fy", "")
        dept = f.get("department", "")
        # Parse line items per account
        accounts = f.getlist("account_code[]")
        amounts  = f.getlist("budget_amount[]")
        items = []
        for ac, amt in zip(accounts, amounts):
            if ac and amt:
                coa = chart_of_accounts_col.find_one({"code": ac}, {"_id": 0})
                items.append({
                    "account_code": ac,
                    "account_name": coa.get("name", ac) if coa else ac,
                    "budget_amount": float(amt),
                    "spent": 0.0,
                })
        bid = f"BUD{get_next_sequence('budget_id'):05d}"
        budgets_col.insert_one({
            "budget_id":  bid,
            "fy":         fy,
            "department": dept,
            "items":      items,
            "total_budget": sum(i["budget_amount"] for i in items),
            "status":     "ACTIVE",
            "created_by": session.get("username"),
            "created_at": datetime.utcnow(),
        })
        flash(f"Budget {bid} created for {dept} — FY {fy}.", "success")
        return redirect(url_for("fin.budget_list"))
    coa      = list(chart_of_accounts_col.find(
        {"type": "Expense"}, {"_id": 0}).sort("code", 1))
    depts    = ["Finance", "Procurement", "Sales", "HR",
                "IT", "Operations", "Admin", "Marketing"]
    cur_year = datetime.utcnow().year
    fys      = [f"{cur_year-1}-{cur_year}", f"{cur_year}-{cur_year+1}"]
    return render_template("finance/budget_form.html",
                           coa=coa, depts=depts, fys=fys)


@fin_bp.route("/budgets/<budget_id>")
@login_required
@permission_required("gl.view")
def view_budget(budget_id):
    budget = budgets_col.find_one({"budget_id": budget_id}, {"_id": 0})
    if not budget:
        flash("Budget not found.", "danger")
        return redirect(url_for("fin.budget_list"))
    # Compute actual spend from GL entries
    for item in budget.get("items", []):
        entries = list(gl_entries_col.find(
            {"debit_account": item["account_code"],
             "date": {"$regex": f"^{budget['fy'][:4]}"}},
            {"_id": 0}
        ))
        item["spent"]    = sum(e.get("amount", 0) for e in entries)
        item["variance"] = item["budget_amount"] - item["spent"]
        item["pct"]      = round(item["spent"] / item["budget_amount"] * 100, 1) if item["budget_amount"] else 0
    return render_template("finance/budget_view.html", budget=budget)


# ═══════════════════════════════════════════════════════════════════
# COST CENTRES
# ═══════════════════════════════════════════════════════════════════

@fin_bp.route("/cost-centres")
@login_required
@permission_required("gl.view")
def cost_centre_list():
    ccs = list(cost_centres_col.find({}, {"_id": 0}).sort("name", 1))
    return render_template("finance/cost_centre_list.html", ccs=ccs)


@fin_bp.route("/cost-centres/create", methods=["GET", "POST"])
@login_required
@permission_required("gl.post")
def create_cost_centre():
    if request.method == "POST":
        f    = request.form
        ccid = f"CC{get_next_sequence('cc_id'):04d}"
        cost_centres_col.insert_one({
            "cc_id":       ccid,
            "name":        f.get("name", ""),
            "type":        f.get("type", "Cost Centre"),  # Cost Centre / Profit Centre
            "department":  f.get("department", ""),
            "manager":     f.get("manager", ""),
            "description": f.get("description", ""),
            "is_active":   True,
            "created_at":  datetime.utcnow(),
        })
        flash(f"Cost Centre {ccid} created.", "success")
        return redirect(url_for("fin.cost_centre_list"))
    return render_template("finance/cost_centre_form.html")


# ═══════════════════════════════════════════════════════════════════
# BANK RECONCILIATION
# ═══════════════════════════════════════════════════════════════════

@fin_bp.route("/bank-accounts")
@login_required
@permission_required("gl.view")
def bank_account_list():
    accounts = list(bank_accounts_col.find({}, {"_id": 0}).sort("name", 1))
    return render_template("finance/bank_accounts.html", accounts=accounts)


@fin_bp.route("/bank-accounts/create", methods=["GET", "POST"])
@login_required
@permission_required("gl.post")
def create_bank_account():
    if request.method == "POST":
        f = request.form
        bank_accounts_col.insert_one({
            "bank_id":     f"BNK{get_next_sequence('bank_id'):04d}",
            "name":        f.get("name", ""),
            "bank_name":   f.get("bank_name", ""),
            "account_no":  f.get("account_no", ""),
            "ifsc":        f.get("ifsc", ""),
            "branch":      f.get("branch", ""),
            "gl_account":  f.get("gl_account", "1000"),
            "opening_bal": float(f.get("opening_bal", 0)),
            "current_bal": float(f.get("opening_bal", 0)),
            "created_at":  datetime.utcnow(),
        })
        flash("Bank account added.", "success")
        return redirect(url_for("fin.bank_account_list"))
    coa = list(chart_of_accounts_col.find({"type": "Asset"}, {"_id": 0}).sort("code", 1))
    return render_template("finance/bank_account_form.html", coa=coa)


@fin_bp.route("/reconciliation/<bank_id>", methods=["GET", "POST"])
@login_required
@permission_required("gl.view")
def reconciliation(bank_id):
    bank = bank_accounts_col.find_one({"bank_id": bank_id}, {"_id": 0})
    if not bank:
        flash("Bank account not found.", "danger")
        return redirect(url_for("fin.bank_account_list"))
    if request.method == "POST":
        # Upload bank statement lines
        stmt_date  = request.form.get("stmt_date", "")
        stmt_lines = []
        dates   = request.form.getlist("txn_date[]")
        descs   = request.form.getlist("txn_desc[]")
        amounts = request.form.getlist("txn_amount[]")
        types   = request.form.getlist("txn_type[]")
        for d, desc, amt, tp in zip(dates, descs, amounts, types):
            if d and amt:
                stmt_lines.append({
                    "date": d, "description": desc,
                    "amount": float(amt), "type": tp,
                    "matched": False, "gl_ref": None,
                })
        if stmt_lines:
            bank_stmts_col.insert_one({
                "bank_id":    bank_id,
                "stmt_date":  stmt_date,
                "lines":      stmt_lines,
                "created_at": datetime.utcnow(),
            })
            flash(f"Statement imported: {len(stmt_lines)} transactions.", "success")
        return redirect(url_for("fin.reconciliation", bank_id=bank_id))

    # Load unmatched statement lines
    stmts = list(bank_stmts_col.find(
        {"bank_id": bank_id, "lines.matched": False},
        {"_id": 0}
    ).sort("stmt_date", -1).limit(10))
    gl_account = bank.get("gl_account", "1000")
    gl_entries = list(gl_entries_col.find(
        {"$or": [{"debit_account": gl_account}, {"credit_account": gl_account}]},
        {"_id": 0}
    ).sort("date", -1).limit(100))
    return render_template("finance/reconciliation.html",
                           bank=bank, stmts=stmts, gl_entries=gl_entries)


@fin_bp.route("/reconciliation/<bank_id>/match", methods=["POST"])
@login_required
@permission_required("gl.post")
def match_transaction(bank_id):
    stmt_id  = request.form.get("stmt_id")
    line_idx = int(request.form.get("line_idx", 0))
    gl_id    = request.form.get("gl_id")
    bank_stmts_col.update_one(
        {"bank_id": bank_id},
        {"$set": {f"lines.{line_idx}.matched": True,
                  f"lines.{line_idx}.gl_ref": gl_id}}
    )
    flash("Transaction matched.", "success")
    return redirect(url_for("fin.reconciliation", bank_id=bank_id))


# ═══════════════════════════════════════════════════════════════════
# BALANCE SHEET
# ═══════════════════════════════════════════════════════════════════

@fin_bp.route("/balance-sheet")
@login_required
@permission_required("gl.view")
def balance_sheet():
    """Generate Balance Sheet from GL entries."""
    coa = list(chart_of_accounts_col.find({}, {"_id": 0}))
    gl  = list(gl_entries_col.find({}, {"_id": 0}))

    # Build account balances
    balances = {}
    for entry in gl:
        dr_acc = entry.get("debit_account")
        cr_acc = entry.get("credit_account")
        amt    = float(entry.get("amount", 0))
        if dr_acc:
            balances[dr_acc] = balances.get(dr_acc, 0) + amt
        if cr_acc:
            balances[cr_acc] = balances.get(cr_acc, 0) - amt

    def get_accounts(type_name, subtype=None):
        result = []
        for acc in coa:
            if acc.get("type") != type_name:
                continue
            if subtype and acc.get("category") != subtype:
                continue
            bal = balances.get(acc["code"], 0)
            # For assets: debit balance is positive
            # For liabilities/equity: credit balance is positive
            if type_name in ("Liability", "Equity"):
                bal = -bal
            result.append({**acc, "balance": bal})
        return result

    assets      = get_accounts("Asset")
    liabilities = get_accounts("Liability")
    equity      = get_accounts("Equity")

    total_assets = sum(a["balance"] for a in assets)
    total_liab   = sum(l["balance"] for l in liabilities)
    total_equity = sum(e["balance"] for e in equity)

    # Add net profit to equity
    income_total   = sum(-balances.get(a["code"], 0) for a in coa if a.get("type") == "Income")
    expense_total  = sum(balances.get(a["code"], 0) for a in coa if a.get("type") == "Expense")
    net_profit     = income_total - expense_total
    total_equity  += net_profit

    return render_template("finance/balance_sheet.html",
                           assets=assets, liabilities=liabilities,
                           equity=equity, total_assets=total_assets,
                           total_liab=total_liab, total_equity=total_equity,
                           net_profit=net_profit,
                           balanced=(abs(total_assets - (total_liab + total_equity)) < 0.01),
                           as_of=datetime.utcnow().strftime("%d %b %Y"))


# ═══════════════════════════════════════════════════════════════════
# CASH FLOW STATEMENT
# ═══════════════════════════════════════════════════════════════════

@fin_bp.route("/cash-flow")
@login_required
@permission_required("gl.view")
def cash_flow():
    """Cash Flow Statement — direct method."""
    from_date = request.args.get("from", datetime.utcnow().replace(
        month=4, day=1).strftime("%Y-%m-%d"))
    to_date   = request.args.get("to", datetime.utcnow().strftime("%Y-%m-%d"))

    # Cash receipts from customers (AR payments)
    ar_payments = list(db["ar_payments"].find(
        {"paid_at": {"$gte": from_date, "$lte": to_date}}, {"_id": 0}))
    cash_in_operations = sum(p.get("amount", 0) for p in ar_payments)

    # Cash paid to suppliers (AP payments)
    ap_pmts = list(ap_payments_col.find(
        {"paid_at": {"$gte": from_date, "$lte": to_date}}, {"_id": 0}))
    cash_out_operations = sum(p.get("amount", 0) for p in ap_pmts)

    # Cash paid to employees (payroll)
    payroll_col = db["payroll"]
    payroll = list(payroll_col.find(
        {"month": {"$gte": from_date[:7]}}, {"_id": 0}))
    cash_out_salaries = sum(p.get("net_salary", 0) for p in payroll)

    # Asset purchases from GL (debit to fixed assets)
    asset_entries = list(gl_entries_col.find(
        {"debit_account": "1500",
         "date": {"$gte": from_date, "$lte": to_date}},
        {"_id": 0}
    ))
    investing_out = sum(e.get("amount", 0) for e in asset_entries)

    ops_net    = cash_in_operations - cash_out_operations - cash_out_salaries
    invest_net = -investing_out
    finance_net = 0  # Simplified
    net_change  = ops_net + invest_net + finance_net

    return render_template("finance/cash_flow.html",
                           from_date=from_date, to_date=to_date,
                           cash_in_operations=cash_in_operations,
                           cash_out_operations=cash_out_operations,
                           cash_out_salaries=cash_out_salaries,
                           ops_net=ops_net,
                           investing_out=investing_out,
                           invest_net=invest_net,
                           finance_net=finance_net,
                           net_change=net_change)


# ═══════════════════════════════════════════════════════════════════
# CREDIT LIMIT ENFORCEMENT API
# ═══════════════════════════════════════════════════════════════════

@fin_bp.route("/credit-check/<customer_id>")
@login_required
def credit_check(customer_id):
    """Return credit status for a customer (used in SO creation)."""
    cust = customers_col.find_one({"customer_id": customer_id}, {"_id": 0})
    if not cust:
        return jsonify({"error": "Customer not found"}), 404
    limit = float(cust.get("credit_limit", 0))
    # Outstanding = sum of unpaid + partial invoice balances
    pipeline = [
        {"$match": {"customer_id": customer_id, "status": {"$in": ["UNPAID", "PARTIAL"]}}},
        {"$group": {"_id": None, "outstanding": {"$sum": "$balance_due"}}}
    ]
    result = list(sales_invoices_col.aggregate(pipeline))
    outstanding = result[0]["outstanding"] if result else 0
    available   = max(0, limit - outstanding) if limit > 0 else float("inf")
    return jsonify({
        "customer_id":  customer_id,
        "customer_name": cust.get("name", ""),
        "credit_limit": limit,
        "outstanding":  outstanding,
        "available":    available,
        "over_limit":   outstanding > limit if limit > 0 else False,
        "limit_set":    limit > 0,
    })
