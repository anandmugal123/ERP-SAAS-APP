"""utils/invoice_pdf.py — PDF generators for all document types."""
from io import BytesIO
from datetime import datetime
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                Paragraph, Spacer, HRFlowable)
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_RIGHT, TA_CENTER, TA_LEFT

NAVY=colors.HexColor("#1F4E79"); BLUE=colors.HexColor("#2E75B6")
LIGHT=colors.HexColor("#D6E4F0"); GREEN=colors.HexColor("#1D9E75")
RED=colors.HexColor("#C00000"); AMBER=colors.HexColor("#BA7517")
GREY=colors.HexColor("#595959"); LGREY=colors.HexColor("#F2F2F2")
WHITE=colors.white; BLACK=colors.black

def _doc(buf):
    return SimpleDocTemplate(buf,pagesize=A4,rightMargin=15*mm,leftMargin=15*mm,
                              topMargin=15*mm,bottomMargin=15*mm)

def _s(name,size=9,color=BLACK,bold=False,align=TA_LEFT):
    return ParagraphStyle(name,fontSize=size,textColor=color,
                          fontName="Helvetica-Bold" if bold else "Helvetica",
                          alignment=align,spaceAfter=1)

def _fmt_date(d):
    if isinstance(d,datetime): return d.strftime("%d %b %Y")
    return str(d) if d else "—"

def _header(doc_type,doc_id,company,party,d1_lbl,d1_val,d2_lbl="",d2_val="",color=BLUE):
    co=[Paragraph(company.get("name","Your Company"),_s("h1",16,NAVY,True)),
        Paragraph(company.get("address",""),_s("a",8,GREY)),
        Paragraph(f"GSTIN: {company.get('gstin','—')} | {company.get('email','')} | {company.get('phone','')}",_s("b",7,GREY))]
    pt=[Paragraph(f"Bill To: {party.get('name','—')}",_s("c",10,BLUE,True)),
        Paragraph(party.get("address",""),_s("d",8,GREY)),
        Paragraph(f"GSTIN: {party.get('gstin',party.get('gst_number','—'))}",_s("e",8,GREY)),
        Paragraph(f"Email: {party.get('email','—')}",_s("f",7,GREY))]
    info=[Paragraph(doc_type,_s("g",14,color,True,TA_RIGHT)),
          Paragraph(f"<b>{doc_id}</b>",_s("h",10,NAVY,True,TA_RIGHT)),
          Paragraph(f"{d1_lbl}: {d1_val}",_s("i",8,GREY,False,TA_RIGHT))]
    if d2_lbl: info.append(Paragraph(f"{d2_lbl}: {d2_val}",_s("j",8,GREY,False,TA_RIGHT)))
    t=Table([[co,pt,info]],colWidths=[65*mm,70*mm,45*mm])
    t.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"TOP"),("LEFTPADDING",(0,0),(-1,-1),0),("RIGHTPADDING",(0,0),(-1,-1),0)]))
    return t

def _items_table(items,ttype,trate,sub,tax,gross):
    hdr=["#","Product","Qty","UOM","Rate (₹)","Amount (₹)"]
    rows=[hdr]
    for i,it in enumerate(items,1):
        rows.append([str(i),it.get("product_name",it.get("product_id","")),
                     f"{float(it.get('quantity',0)):.2f}",it.get("uom","PCS"),
                     f"{float(it.get('unit_price',0)):,.2f}",
                     f"{float(it.get('line_total',float(it.get('quantity',0))*float(it.get('unit_price',0)))):,.2f}"])
    rows.append(["","","","","Subtotal:",f"₹{sub:,.2f}"])
    if "CGST" in ttype or "SGST" in ttype:
        rows.append(["","","","",f"CGST ({trate/2:.1f}%):",f"₹{tax/2:,.2f}"])
        rows.append(["","","","",f"SGST ({trate/2:.1f}%):",f"₹{tax/2:,.2f}"])
    else:
        rows.append(["","","","",f"IGST ({trate:.0f}%):",f"₹{tax:,.2f}"])
    rows.append(["","","","","GROSS TOTAL:",f"₹{gross:,.2f}"])
    n=len(rows)
    t=Table(rows,colWidths=[8*mm,75*mm,18*mm,15*mm,32*mm,32*mm],repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND",(0,0),(-1,0),NAVY),("TEXTCOLOR",(0,0),(-1,0),WHITE),
        ("FONTNAME",(0,0),(-1,0),"Helvetica-Bold"),("FONTSIZE",(0,0),(-1,-1),8),
        ("ROWBACKGROUNDS",(0,1),(-1,n-4),[WHITE,LGREY]),
        ("ALIGN",(2,0),(-1,-1),"RIGHT"),("ALIGN",(0,0),(0,-1),"CENTER"),
        ("FONTNAME",(4,n-3),(-1,n-1),"Helvetica-Bold"),
        ("BACKGROUND",(0,n-1),(-1,n-1),LIGHT),("FONTSIZE",(4,n-1),(-1,n-1),10),
        ("TEXTCOLOR",(4,n-1),(-1,n-1),NAVY),
        ("LINEABOVE",(0,n-3),(-1,n-3),0.5,GREY),
        ("LINEABOVE",(0,n-1),(-1,n-1),1,NAVY),("LINEBELOW",(0,n-1),(-1,n-1),1,NAVY),
        ("TOPPADDING",(0,0),(-1,-1),4),("BOTTOMPADDING",(0,0),(-1,-1),4),
        ("LEFTPADDING",(0,0),(-1,-1),4),("RIGHTPADDING",(0,0),(-1,-1),4),
    ]))
    return t

def _words(amount):
    try:
        n=int(amount)
        u=["","One","Two","Three","Four","Five","Six","Seven","Eight","Nine","Ten",
           "Eleven","Twelve","Thirteen","Fourteen","Fifteen","Sixteen","Seventeen","Eighteen","Nineteen"]
        t=["","","Twenty","Thirty","Forty","Fifty","Sixty","Seventy","Eighty","Ninety"]
        def b1000(n):
            if n==0: return ""
            if n<20: return u[n]
            return t[n//10]+(" "+u[n%10] if n%10 else "")
        def b100k(n):
            if n<100: return b1000(n)
            return u[n//100]+" Hundred"+((" "+b1000(n%100)) if n%100 else "")
        r=""
        if n>=10000000: r+=b100k(n//10000000)+" Crore "; n%=10000000
        if n>=100000:   r+=b100k(n//100000)+" Lakh ";   n%=100000
        if n>=1000:     r+=b100k(n//1000)+" Thousand ";  n%=1000
        r+=b100k(n)
        return r.strip()+" Rupees Only"
    except: return ""

def _footer(company,amount_words,note=""):
    bank=f"Bank: {company.get('bank_name','—')} | A/C: {company.get('bank_account','—')} | IFSC: {company.get('ifsc','—')}"
    left=[Paragraph("Amount in words:",_s("aw",8,GREY)),
          Paragraph(f"<b>{amount_words}</b>",_s("awv",9,BLACK,True)),
          Spacer(1,4*mm),
          Paragraph("Bank Details:",_s("bd",8,GREY)),
          Paragraph(bank,_s("bv",7,GREY))]
    if note: left+=[Spacer(1,3*mm),Paragraph(f"Note: {note}",_s("n",7,GREY))]
    right=[Paragraph(f"For {company.get('name','')}",_s("fo",8,GREY,False,TA_RIGHT)),
           Spacer(1,12*mm),
           HRFlowable(width=40*mm,thickness=0.5,color=GREY),
           Paragraph(f"<b>{company.get('authorized_signatory','Authorised Signatory')}</b>",
                     _s("as",8,NAVY,True,TA_RIGHT))]
    tab=Table([[left,right]],colWidths=[120*mm,60*mm])
    tab.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"TOP"),
                              ("LEFTPADDING",(0,0),(-1,-1),0),("RIGHTPADDING",(0,0),(-1,-1),0)]))
    return tab

def _build(elements):
    buf=BytesIO()
    doc=_doc(buf); doc.build(elements); buf.seek(0); return buf

def generate_invoice_pdf(inv,cust,company):
    e=[_header("TAX INVOICE",inv["invoice_id"],company,cust,
               "Date",_fmt_date(inv.get("created_at")),"Due",_fmt_date(inv.get("due_date"))),
       Spacer(1,4*mm),HRFlowable(width="100%",thickness=1,color=BLUE),Spacer(1,3*mm),
       _items_table(inv.get("line_items",[]),inv.get("tax_type","IGST"),
                    inv.get("tax_rate",18),inv.get("subtotal",0),
                    inv.get("tax_amount",0),inv.get("gross_total",0)),
       Spacer(1,4*mm),HRFlowable(width="100%",thickness=0.5,color=GREY),Spacer(1,3*mm),
       _footer(company,_words(inv.get("gross_total",0)))]
    return _build(e)

def generate_proforma_pdf(pf,cust,company):
    e=[_header("PROFORMA INVOICE",pf["proforma_id"],company,cust,
               "Date",_fmt_date(pf.get("date")),"Valid Until",_fmt_date(pf.get("valid_until")),AMBER),
       Spacer(1,4*mm),HRFlowable(width="100%",thickness=1,color=AMBER),Spacer(1,3*mm),
       _items_table(pf.get("line_items",[]),pf.get("tax_type","IGST"),
                    pf.get("tax_rate",18),pf.get("subtotal",0),
                    pf.get("tax_amount",0),pf.get("gross_total",0)),
       Spacer(1,4*mm),HRFlowable(width="100%",thickness=0.5,color=GREY),Spacer(1,3*mm),
       _footer(company,_words(pf.get("gross_total",0)),"This is a Proforma Invoice — not a tax document.")]
    return _build(e)

def generate_credit_note_pdf(cn,cust,company):
    e=[_header("CREDIT NOTE",cn["cn_id"],company,cust,
               "Date",_fmt_date(cn.get("created_at")),"Against Invoice",cn.get("invoice_id","—"),GREEN),
       Spacer(1,3*mm),Paragraph(f"<b>Reason:</b> {cn.get('reason','—')}",_s("r",9,GREY)),
       Spacer(1,3*mm),HRFlowable(width="100%",thickness=1,color=GREEN),Spacer(1,3*mm),
       _items_table(cn.get("line_items",[]),cn.get("tax_type","IGST"),
                    cn.get("tax_rate",18),cn.get("subtotal",0),
                    cn.get("tax_amount",0),cn.get("gross_total",0)),
       Spacer(1,4*mm),HRFlowable(width="100%",thickness=0.5,color=GREY),Spacer(1,3*mm),
       _footer(company,_words(cn.get("gross_total",0)))]
    return _build(e)

def generate_debit_note_pdf(dn,supplier,company):
    e=[_header("DEBIT NOTE",dn["dn_id"],company,supplier,
               "Date",_fmt_date(dn.get("created_at")),"Against AP Invoice",dn.get("ap_invoice_id","—"),RED),
       Spacer(1,3*mm),Paragraph(f"<b>Reason:</b> {dn.get('reason','—')}",_s("r",9,GREY)),
       Spacer(1,3*mm),HRFlowable(width="100%",thickness=1,color=RED),Spacer(1,3*mm),
       _items_table(dn.get("line_items",[]),dn.get("tax_type","IGST"),
                    dn.get("tax_rate",18),dn.get("subtotal",0),
                    dn.get("tax_amount",0),dn.get("gross_total",0)),
       Spacer(1,4*mm),HRFlowable(width="100%",thickness=0.5,color=GREY),Spacer(1,3*mm),
       _footer(company,_words(dn.get("gross_total",0)))]
    return _build(e)
