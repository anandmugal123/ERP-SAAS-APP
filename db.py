from pymongo import MongoClient
from config import Config

client = MongoClient(Config.MONGO_URI)
db = client.get_default_database()

# Collections
company_col = db["company"]
suppliers_col = db["suppliers"]
products_col = db["products"]
purchase_orders_col = db["purchase_orders"]
stock_col = db["stock"]
transactions_col = db["transactions"]
counters_col = db["counters"]
users_col = db["users"]


# ── Enterprise collections ────────────────────────────────────────
credit_notes_col    = db["credit_notes"]
debit_notes_col     = db["debit_notes"]
proforma_col        = db["proforma_invoices"]
budgets_col         = db["budgets"]
cost_centres_col    = db["cost_centres"]
bank_accounts_col   = db["bank_accounts"]
bank_txns_col       = db["bank_transactions"]
currencies_col      = db["currencies"]
forex_col           = db["forex_rates"]
bom_col             = db["bill_of_materials"]
production_col      = db["production_orders"]
irn_col             = db["irn_records"]
eway_col            = db["eway_bills"]
tds_col             = db["tds_returns"]
pf_challan_col      = db["pf_challans"]
attendance_col      = db["attendance"]
leave_types_col     = db["leave_types"]
leave_apps_col      = db["leave_applications"]
leave_balance_col   = db["leave_balances"]
loans_col           = db["employee_loans"]
appraisal_col       = db["appraisals"]

def get_next_sequence(name):
    result = counters_col.find_one_and_update(
        {"_id": name},
        {"$inc": {"seq": 1}},
        upsert=True,
        return_document=True
    )
    return result["seq"]


def get_next_po_id():
    seq = get_next_sequence("po_id")
    return f"PO{seq:05d}"


def get_next_product_id():
    seq = get_next_sequence("product_id")
    return f"PRD{seq:05d}"


def get_next_supplier_id():
    seq = get_next_sequence("supplier_id")
    return f"SUP{seq:05d}"


# Workflow collections
workflow_rules_col   = db["workflow_rules"]
approval_requests_col = db["approval_requests"]
audit_log_col        = db["audit_log"]


def get_next_approval_id():
    seq = get_next_sequence("approval_id")
    return f"APR{seq:05d}"

# ── New ERP modules ───────────────────────────────────────────────
customers_col       = db["customers"]
sales_orders_col    = db["sales_orders"]
sales_invoices_col  = db["sales_invoices"]
delivery_notes_col  = db["delivery_notes"]

ap_invoices_col     = db["ap_invoices"]      # Accounts Payable
ar_payments_col     = db["ar_payments"]      # Customer payments received
ap_payments_col     = db["ap_payments"]      # Payments made to suppliers

gl_entries_col      = db["gl_entries"]       # General Ledger journal entries
chart_of_accounts_col = db["chart_of_accounts"]

employees_col       = db["employees"]
attendance_col      = db["attendance"]
payroll_col         = db["payroll"]

assets_col          = db["fixed_assets"]
asset_depreciation_col = db["asset_depreciation"]

batches_col         = db["batches"]          # Batch/lot tracking
warehouses_col      = db["warehouses"]
bin_locations_col   = db["bin_locations"]

gst_transactions_col = db["gst_transactions"]


def get_next_customer_id():
    return f"CUS{get_next_sequence('customer_id'):05d}"

def get_next_so_id():
    return f"SO{get_next_sequence('so_id'):05d}"

def get_next_inv_id():
    return f"INV{get_next_sequence('inv_id'):05d}"

def get_next_ap_id():
    return f"AP{get_next_sequence('ap_id'):05d}"

def get_next_dn_id():
    return f"DN{get_next_sequence('dn_id'):05d}"

def get_next_emp_id():
    return f"EMP{get_next_sequence('emp_id'):05d}"

def get_next_asset_id():
    return f"AST{get_next_sequence('asset_id'):05d}"

def get_next_gl_id():
    return f"GL{get_next_sequence('gl_id'):05d}"

def get_next_batch_id():
    return f"BAT{get_next_sequence('batch_id'):05d}"

def get_next_warehouse_id():
    return f"WH{get_next_sequence('warehouse_id'):05d}"
