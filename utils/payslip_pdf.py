"""utils/payslip_pdf.py — Payslip PDF generator."""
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
GREY=colors.HexColor("#595959"); LGREY=colors.HexColor("#F2F2F2")
WHITE=colors.white; BLACK=colors.black; GREEN=colors.HexColor("#1D9E75")

def _s(n,sz=9,c=BLACK,bold=False,align=TA_LEFT):
    return ParagraphStyle(n,fontSize=sz,textColor=c,fontName="Helvetica-Bold" if bold else "Helvetica",alignment=align,spaceAfter=2)

def generate_payslip_pdf(record, emp, company, month):
    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, rightMargin=15*mm, leftMargin=15*mm, topMargin=15*mm, bottomMargin=15*mm)
    elems = []

    # Header
    header_data = [
        [Paragraph(company.get("name","Your Company"), _s("h1",18,NAVY,True)),
         Paragraph("PAYSLIP", _s("h2",20,BLUE,True,TA_RIGHT))],
        [Paragraph(company.get("address",""), _s("a",8,GREY)),
         Paragraph(f"Month: <b>{month}</b>", _s("b",10,NAVY,False,TA_RIGHT))],
    ]
    ht = Table(header_data, colWidths=[120*mm, 60*mm])
    ht.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"TOP"),("LEFTPADDING",(0,0),(-1,-1),0),("RIGHTPADDING",(0,0),(-1,-1),0)]))
    elems.append(ht)
    elems.append(HRFlowable(width="100%", thickness=1.5, color=BLUE))
    elems.append(Spacer(1, 4*mm))

    # Employee details
    emp_data = [
        ["Employee ID:", emp.get("emp_id",""), "Department:", emp.get("department","")],
        ["Employee Name:", emp.get("name",""), "Designation:", emp.get("designation","")],
        ["PAN:", emp.get("pan",""), "Bank A/C:", emp.get("bank_account","")],
    ]
    et = Table(emp_data, colWidths=[35*mm, 55*mm, 35*mm, 55*mm])
    et.setStyle(TableStyle([
        ("FONTNAME",(0,0),(0,-1),"Helvetica-Bold"), ("FONTNAME",(2,0),(2,-1),"Helvetica-Bold"),
        ("FONTSIZE",(0,0),(-1,-1),8), ("TEXTCOLOR",(0,0),(0,-1),GREY), ("TEXTCOLOR",(2,0),(2,-1),GREY),
        ("TOPPADDING",(0,0),(-1,-1),3), ("BOTTOMPADDING",(0,0),(-1,-1),3),
        ("BACKGROUND",(0,0),(-1,-1),LGREY), ("ROWBACKGROUNDS",(0,0),(-1,-1),[LGREY, WHITE]),
    ]))
    elems.append(et)
    elems.append(Spacer(1, 5*mm))

    # Earnings & Deductions table
    earnings = [
        ("Basic Salary", record.get("basic_salary", 0)),
        ("HRA", record.get("hra", 0)),
        ("Allowances", record.get("allowances", 0)),
    ]
    deductions = [
        ("PF Deduction (12%)", record.get("pf_deduction", 0)),
        ("ESI Deduction (1.75%)", record.get("esi_deduction", 0)),
        ("TDS", record.get("tds_deduction", 0)),
        ("Loan Recovery", record.get("loan_recovery", 0)),
    ]
    gross = record.get("gross_salary", sum(v for _,v in earnings))
    net   = record.get("net_salary", 0)
    total_ded = sum(v for _,v in deductions)

    max_rows = max(len(earnings), len(deductions))
    rows = [["EARNINGS", "Amount (₹)", "DEDUCTIONS", "Amount (₹)"]]
    for i in range(max_rows):
        e_lbl, e_val = earnings[i] if i < len(earnings) else ("", "")
        d_lbl, d_val = deductions[i] if i < len(deductions) else ("", "")
        rows.append([e_lbl, f"{e_val:,.2f}" if e_val != "" else "",
                     d_lbl, f"{d_val:,.2f}" if d_val != "" else ""])
    rows.append(["Gross Salary", f"{gross:,.2f}", "Total Deductions", f"{total_ded:,.2f}"])

    st = Table(rows, colWidths=[65*mm, 25*mm, 65*mm, 25*mm])
    st.setStyle(TableStyle([
        ("BACKGROUND",(0,0),(1,0),NAVY), ("BACKGROUND",(2,0),(3,0),NAVY),
        ("TEXTCOLOR",(0,0),(-1,0),WHITE), ("FONTNAME",(0,0),(-1,0),"Helvetica-Bold"),
        ("FONTSIZE",(0,0),(-1,-1),8),
        ("ROWBACKGROUNDS",(0,1),(-1,-2),[WHITE, LGREY]),
        ("FONTNAME",(0,-1),(-1,-1),"Helvetica-Bold"),
        ("BACKGROUND",(0,-1),(-1,-1),colors.HexColor("#D6E4F0")),
        ("ALIGN",(1,0),(1,-1),"RIGHT"), ("ALIGN",(3,0),(3,-1),"RIGHT"),
        ("TOPPADDING",(0,0),(-1,-1),4), ("BOTTOMPADDING",(0,0),(-1,-1),4),
        ("LEFTPADDING",(0,0),(-1,-1),6), ("RIGHTPADDING",(0,0),(-1,-1),6),
        ("LINEABOVE",(0,-1),(-1,-1),0.5,GREY),
    ]))
    elems.append(st)
    elems.append(Spacer(1, 5*mm))

    # Net pay
    net_data = [["NET PAY", f"₹{net:,.2f}"]]
    nt = Table(net_data, colWidths=[140*mm, 40*mm])
    nt.setStyle(TableStyle([
        ("BACKGROUND",(0,0),(-1,-1),NAVY), ("TEXTCOLOR",(0,0),(-1,-1),WHITE),
        ("FONTNAME",(0,0),(-1,-1),"Helvetica-Bold"), ("FONTSIZE",(0,0),(-1,-1),12),
        ("ALIGN",(1,0),(1,0),"RIGHT"), ("TOPPADDING",(0,0),(-1,-1),8),
        ("BOTTOMPADDING",(0,0),(-1,-1),8), ("LEFTPADDING",(0,0),(-1,-1),10),
        ("RIGHTPADDING",(0,0),(-1,-1),10),
    ]))
    elems.append(nt)
    elems.append(Spacer(1, 8*mm))

    # Footer
    footer_data = [[
        [Paragraph("Employee Signature", _s("es",8,GREY)), Spacer(1,10*mm), HRFlowable(width=50*mm, thickness=0.5, color=GREY)],
        [Paragraph("For " + company.get("name",""), _s("co",8,GREY,False,TA_RIGHT)), Spacer(1,10*mm), HRFlowable(width=50*mm, thickness=0.5, color=GREY), Paragraph(company.get("authorized_signatory","Authorised Signatory"), _s("as",8,NAVY,True,TA_RIGHT))],
    ]]
    ft = Table(footer_data, colWidths=[90*mm, 90*mm])
    ft.setStyle(TableStyle([("VALIGN",(0,0),(-1,-1),"BOTTOM"),("LEFTPADDING",(0,0),(-1,-1),0),("RIGHTPADDING",(0,0),(-1,-1),0)]))
    elems.append(ft)
    elems.append(Spacer(1,4*mm))
    elems.append(Paragraph("This is a computer-generated payslip. No signature required.", _s("disc",7,GREY,False,TA_CENTER)))

    doc.build(elems)
    buf.seek(0)
    return buf
