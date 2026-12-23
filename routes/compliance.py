"""routes/compliance.py — Phase 3: Indian Regulatory Compliance"""
from flask import (Blueprint, request, redirect, url_for, flash,
                   render_template, session, jsonify, make_response)
from datetime import datetime
from auth import login_required, permission_required
from db import db, sales_invoices_col, customers_col, ap_invoices_col, suppliers_col, employees_col
import json

compliance_bp = Blueprint("compliance", __name__, url_prefix="/compliance")
einvoice_col = db["einvoices"]
eway_col     = db["eway_bills"]
tds_col      = db["tds_entries"]

def _next(name):
    from db import counters_col
    r = counters_col.find_one_and_update({"_id": name},{"$inc":{"seq":1}},upsert=True,return_document=True)
    return r["seq"]

def _quarter():
    m=datetime.utcnow().month; y=datetime.utcnow().year
    if m<=3: return f"Q4-{y-1}-{y}"
    if m<=6: return f"Q1-{y}-{y+1}"
    if m<=9: return f"Q2-{y}-{y+1}"
    return f"Q3-{y}-{y+1}"

@compliance_bp.route("/einvoice")
@login_required
@permission_required("gst.view")
def einvoice_list():
    items = list(einvoice_col.find({},{"_id":0}).sort("created_at",-1).limit(100))
    return render_template("compliance/einvoice_list.html", items=items)

@compliance_bp.route("/einvoice/generate/<invoice_id>", methods=["GET","POST"])
@login_required
@permission_required("gst.file")
def generate_einvoice(invoice_id):
    inv  = sales_invoices_col.find_one({"invoice_id":invoice_id},{"_id":0})
    if not inv: flash("Invoice not found.","danger"); return redirect(url_for("sales.invoice_list"))
    cust    = customers_col.find_one({"customer_id":inv.get("customer_id")},{"_id":0}) or {}
    company = db["company"].find_one({},{"_id":0}) or {}
    if request.method == "POST":
        f = request.form
        sales_invoices_col.update_one({"invoice_id":invoice_id},{"$set":{"irn":f.get("irn",""),"ack_no":f.get("ack_no",""),"ack_date":f.get("ack_date",""),"einvoiced_at":datetime.utcnow()}})
        einvoice_col.insert_one({"invoice_id":invoice_id,"irn":f.get("irn",""),"ack_no":f.get("ack_no",""),"ack_date":f.get("ack_date",""),"status":"ACTIVE","created_at":datetime.utcnow()})
        flash(f"IRN saved for {invoice_id}.","success")
        return redirect(url_for("sales.view_invoice",invoice_id=invoice_id))
    # Build IRP JSON
    items=[]
    for i,item in enumerate(inv.get("line_items",[]),1):
        amt=float(item.get("quantity",0))*float(item.get("unit_price",0))
        trate=float(inv.get("tax_rate",18)); tamt=round(amt*trate/100,2)
        items.append({"SlNo":str(i),"PrdDesc":item.get("product_name",""),"IsServc":"N","HsnCd":item.get("hsn_code",""),"Qty":float(item.get("quantity",0)),"Unit":item.get("uom","NOS"),"UnitPrice":float(item.get("unit_price",0)),"TotAmt":amt,"AssAmt":amt,"GstRt":trate,"IgstAmt":tamt if inv.get("tax_type")=="IGST" else 0,"CgstAmt":tamt/2 if inv.get("tax_type")!="IGST" else 0,"SgstAmt":tamt/2 if inv.get("tax_type")!="IGST" else 0,"TotItemVal":amt+tamt})
    dt = inv.get("created_at",datetime.utcnow())
    irp = {"Version":"1.1","TranDtls":{"TaxSch":"GST","SupTyp":"B2B","RegRev":"N"},"DocDtls":{"Typ":"INV","No":invoice_id,"Dt":dt.strftime("%d/%m/%Y") if isinstance(dt,datetime) else str(dt)[:10]},"SellerDtls":{"Gstin":company.get("gstin",""),"LglNm":company.get("name",""),"Addr1":company.get("address",""),"Loc":company.get("city",""),"Pin":int(company.get("pincode",0) or 0),"Stcd":company.get("state_code","")},"BuyerDtls":{"Gstin":cust.get("gstin","URP"),"LglNm":cust.get("name",""),"Addr1":cust.get("address",""),"Loc":cust.get("city",""),"Pin":int(cust.get("pincode",0) or 0),"Stcd":cust.get("state_code",""),"Pos":cust.get("state_code","")},"ValDtls":{"AssVal":inv.get("subtotal",0),"IgstVal":inv.get("tax_amount",0) if inv.get("tax_type")=="IGST" else 0,"CgstVal":inv.get("tax_amount",0)/2 if inv.get("tax_type")!="IGST" else 0,"SgstVal":inv.get("tax_amount",0)/2 if inv.get("tax_type")!="IGST" else 0,"TotInvVal":inv.get("gross_total",0)},"ItemList":items}
    return render_template("compliance/einvoice_form.html",inv=inv,cust=cust,company=company,irp_json=json.dumps(irp,indent=2))

@compliance_bp.route("/eway-bills")
@login_required
@permission_required("gst.view")
def eway_list():
    bills = list(eway_col.find({},{"_id":0}).sort("created_at",-1).limit(100))
    return render_template("compliance/eway_list.html", bills=bills)

@compliance_bp.route("/eway-bills/create", methods=["GET","POST"])
@login_required
@permission_required("gst.file")
def create_eway():
    if request.method == "POST":
        f=request.form
        eid=f"EWB{_next('eway_id'):08d}"
        doc={"eway_id":eid,"ewb_no":f.get("ewb_no",""),"invoice_id":f.get("invoice_id",""),"vehicle_no":f.get("vehicle_no",""),"transport_id":f.get("transport_id",""),"from_place":f.get("from_place",""),"to_place":f.get("to_place",""),"distance_km":int(f.get("distance_km",0) or 0),"total_value":float(f.get("total_value",0)),"valid_upto":f.get("valid_upto",""),"status":"ACTIVE","created_by":session.get("username"),"created_at":datetime.utcnow()}
        eway_col.insert_one(doc)
        if doc["invoice_id"]: sales_invoices_col.update_one({"invoice_id":doc["invoice_id"]},{"$set":{"eway_bill_no":doc["ewb_no"]}})
        flash(f"e-Way Bill {eid} recorded.","success")
        return redirect(url_for("compliance.eway_list"))
    invoices = list(sales_invoices_col.find({},{"_id":0,"invoice_id":1,"gross_total":1}).sort("created_at",-1).limit(100))
    company = db["company"].find_one({},{"_id":0}) or {}
    return render_template("compliance/eway_form.html", invoices=invoices, company=company)

@compliance_bp.route("/gstr3b")
@login_required
@permission_required("gst.view")
def gstr3b():
    month = request.args.get("month", datetime.utcnow().strftime("%Y-%m"))
    gst_col = db["gst_transactions"]
    def _agg(type_filter):
        return list(gst_col.aggregate([
            {"$match":{"type":type_filter,"date":{"$regex":f"^{month}"}}},
            {"$group":{"_id":"$tax_type","taxable":{"$sum":"$taxable_amount"},"tax":{"$sum":"$tax_amount"}}}
        ]))
    out_data=_agg("OUTPUT"); in_data=_agg("INPUT")
    rev_out=list(gst_col.aggregate([{"$match":{"type":"OUTPUT_REVERSAL","date":{"$regex":f"^{month}"}}},{"$group":{"_id":None,"tax":{"$sum":"$tax_amount"}}}]))
    rev_in=list(gst_col.aggregate([{"$match":{"type":"INPUT_REVERSAL","date":{"$regex":f"^{month}"}}},{"$group":{"_id":None,"tax":{"$sum":"$tax_amount"}}}]))
    total_taxable=sum(d["taxable"] for d in out_data)
    igst_out=next((d["tax"] for d in out_data if d["_id"]=="IGST"),0)
    cgst_out=next((d["tax"]/2 for d in out_data if d["_id"] and "CGST" in str(d["_id"])),0)
    sgst_out=cgst_out
    igst_itc=next((d["tax"] for d in in_data if d["_id"]=="IGST"),0)
    cgst_itc=next((d["tax"]/2 for d in in_data if d["_id"] and "CGST" in str(d["_id"])),0)
    sgst_itc=cgst_itc
    out_rev=rev_out[0]["tax"] if rev_out else 0
    in_rev=rev_in[0]["tax"] if rev_in else 0
    net_igst=(igst_out-out_rev)-(igst_itc-in_rev)
    net_cgst=cgst_out-cgst_itc; net_sgst=sgst_out-sgst_itc
    return render_template("compliance/gstr3b.html",month=month,total_taxable=total_taxable,igst_out=igst_out,cgst_out=cgst_out,sgst_out=sgst_out,igst_itc=igst_itc,cgst_itc=cgst_itc,sgst_itc=sgst_itc,out_rev=out_rev,in_rev=in_rev,net_igst=net_igst,net_cgst=net_cgst,net_sgst=net_sgst,total_net=net_igst+net_cgst+net_sgst)

@compliance_bp.route("/tds")
@login_required
@permission_required("gl.view")
def tds_list():
    quarter=request.args.get("quarter",_quarter())
    entries=list(tds_col.find({"quarter":quarter},{"_id":0}).sort("created_at",-1))
    sups={s["supplier_id"]:s for s in suppliers_col.find({},{"_id":0})}
    total=sum(e.get("tds_amount",0) for e in entries)
    for e in entries: e["supplier_name"]=sups.get(e.get("supplier_id"),{}).get("name","—")
    y=datetime.utcnow().year
    quarters=[f"Q1-{y}-{y+1}",f"Q2-{y}-{y+1}",f"Q3-{y}-{y+1}",f"Q4-{y-1}-{y}"]
    return render_template("compliance/tds_list.html",entries=entries,quarter=quarter,total=total,quarters=quarters)

@compliance_bp.route("/tds/record", methods=["POST"])
@login_required
@permission_required("gl.post")
def record_tds():
    f=request.form
    tds_col.insert_one({"tds_id":f"TDS{_next('tds_id'):06d}","supplier_id":f.get("supplier_id",""),"pan":f.get("pan",""),"section":f.get("section","194C"),"payment_date":f.get("payment_date",""),"payment_amt":float(f.get("payment_amt",0)),"tds_rate":float(f.get("tds_rate",2)),"tds_amount":float(f.get("tds_amount",0)),"challan_no":f.get("challan_no",""),"quarter":f.get("quarter",_quarter()),"created_by":session.get("username"),"created_at":datetime.utcnow()})
    flash("TDS entry recorded.","success")
    return redirect(url_for("compliance.tds_list"))

@compliance_bp.route("/pf-ecr/<month>")
@login_required
@permission_required("payroll.view")
def pf_ecr(month):
    payroll_col=db["payroll"]
    records=list(payroll_col.find({"month":month},{"_id":0}))
    emps={e["emp_id"]:e for e in employees_col.find({},{"_id":0})}
    rows=[]; total_pf=0; total_eps=0
    for r in records:
        emp=emps.get(r.get("emp_id"),{})
        pf=r.get("pf_deduction",0); eps=min(r.get("basic_salary",0)*0.0833,1250)
        rows.append({"emp_id":r.get("emp_id",""),"uan":emp.get("uan",""),"name":emp.get("name",""),"basic":r.get("basic_salary",0),"gross":r.get("gross_salary",0),"ee_pf":pf,"er_eps":eps,"er_epf":pf-eps,"total":pf*2})
        total_pf+=pf*2; total_eps+=eps
    company=db["company"].find_one({},{"_id":0}) or {}
    return render_template("compliance/pf_ecr.html",month=month,rows=rows,total_pf=total_pf,total_eps=total_eps,company=company)
