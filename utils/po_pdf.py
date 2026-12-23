import os
from datetime import datetime
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer,
    HRFlowable, PageBreak
)
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT
from reportlab.platypus import KeepTogether
from config import Config


def generate_po_pdf(po, company, supplier):
    os.makedirs(Config.PDF_DIR, exist_ok=True)
    filename = f"PO_{po.get('po_id', 'UNKNOWN')}_{datetime.now().strftime('%Y%m%d%H%M%S')}.pdf"
    filepath = os.path.join(Config.PDF_DIR, filename)

    doc = SimpleDocTemplate(
        filepath, pagesize=A4,
        rightMargin=15*mm, leftMargin=15*mm,
        topMargin=15*mm, bottomMargin=20*mm,
        title=f"Purchase Order {po.get('po_id', '')}"
    )

    styles = getSampleStyleSheet()
    PRIMARY = colors.HexColor("#1a56db")
    LIGHT_BG = colors.HexColor("#f3f4f6")
    DARK_TEXT = colors.HexColor("#111827")
    MUTED = colors.HexColor("#6b7280")

    title_style = ParagraphStyle("title", parent=styles["Normal"],
        fontSize=18, fontName="Helvetica-Bold", textColor=PRIMARY, alignment=TA_LEFT)
    h2_style = ParagraphStyle("h2", parent=styles["Normal"],
        fontSize=10, fontName="Helvetica-Bold", textColor=DARK_TEXT)
    normal_style = ParagraphStyle("normal", parent=styles["Normal"],
        fontSize=9, fontName="Helvetica", textColor=DARK_TEXT)
    small_style = ParagraphStyle("small", parent=styles["Normal"],
        fontSize=8, fontName="Helvetica", textColor=MUTED)
    right_style = ParagraphStyle("right", parent=styles["Normal"],
        fontSize=9, fontName="Helvetica", textColor=DARK_TEXT, alignment=TA_RIGHT)
    center_style = ParagraphStyle("center", parent=styles["Normal"],
        fontSize=9, fontName="Helvetica", textColor=DARK_TEXT, alignment=TA_CENTER)

    elements = []

    # Header: Company + PO Info
    header_data = [
        [
            Paragraph(company.get("name", "Company Name"), title_style),
            Paragraph("PURCHASE ORDER", ParagraphStyle("po_head", parent=styles["Normal"],
                fontSize=14, fontName="Helvetica-Bold", textColor=PRIMARY, alignment=TA_RIGHT))
        ],
        [
            Paragraph(f"GSTIN: {company.get('gstin', '')}<br/>{company.get('address', '')}<br/>"
                      f"Email: {company.get('email', '')} | Ph: {company.get('phone', '')}", small_style),
            Paragraph(f"<b>PO No:</b> {po.get('po_id', '')}<br/>"
                      f"<b>Date:</b> {po.get('created_at', datetime.utcnow()).strftime('%d %b %Y') if hasattr(po.get('created_at', ''), 'strftime') else str(po.get('created_at', ''))[:10]}<br/>"
                      f"<b>Status:</b> {po.get('status', 'OPEN')}",
                      ParagraphStyle("right_small", parent=styles["Normal"], fontSize=9, alignment=TA_RIGHT))
        ]
    ]
    header_table = Table(header_data, colWidths=[100*mm, 80*mm])
    header_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 1), (-1, 1), 1, PRIMARY),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    elements.append(header_table)
    elements.append(Spacer(1, 6*mm))

    # Supplier block
    elements.append(Paragraph("Bill To / Supplier:", small_style))
    elements.append(Spacer(1, 1*mm))
    sup_table = Table([[
        Paragraph(f"<b>{supplier.get('name', '')}</b><br/>{supplier.get('address', '')}<br/>"
                  f"GSTIN: {supplier.get('gst_number', '')}<br/>"
                  f"Email: {supplier.get('email', '')} | Mobile: {supplier.get('mobile', '')}", normal_style)
    ]], colWidths=[180*mm])
    sup_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#d1d5db")),
        ("PADDING", (0, 0), (-1, -1), 8),
    ]))
    elements.append(sup_table)
    elements.append(Spacer(1, 5*mm))

    # Line items table
    col_headers = ["#", "Product ID", "Description", "UOM", "Qty", "Rcvd", "Pending", "Unit Price", "Total"]
    col_widths = [8*mm, 22*mm, 50*mm, 12*mm, 13*mm, 13*mm, 13*mm, 20*mm, 22*mm]

    table_data = [[Paragraph(h, ParagraphStyle("th", parent=styles["Normal"],
        fontSize=8, fontName="Helvetica-Bold", textColor=colors.white, alignment=TA_CENTER))
        for h in col_headers]]

    for item in po.get("line_items", []):
        qty = float(item.get("quantity", 0))
        rcvd = float(item.get("received_qty", 0))
        pending = qty - rcvd
        unit_price = float(item.get("unit_price", 0))
        total = qty * unit_price
        row = [
            Paragraph(str(item.get("line_no", "")), center_style),
            Paragraph(item.get("product_id", ""), small_style),
            Paragraph(item.get("description", ""), normal_style),
            Paragraph(item.get("uom", ""), center_style),
            Paragraph(f"{qty:.2f}", center_style),
            Paragraph(f"{rcvd:.2f}", center_style),
            Paragraph(f"{pending:.2f}", center_style),
            Paragraph(f"{unit_price:,.2f}", right_style),
            Paragraph(f"{total:,.2f}", right_style),
        ]
        table_data.append(row)

    items_table = Table(table_data, colWidths=col_widths, repeatRows=1)
    items_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), PRIMARY),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
        ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#e5e7eb")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    elements.append(items_table)
    elements.append(Spacer(1, 5*mm))

    # Tax summary
    subtotal = float(po.get("subtotal", 0))
    tax_amount = float(po.get("tax_amount", 0))
    gross_total = float(po.get("gross_total", 0))
    tax_type = po.get("tax_type", "CGST/SGST")
    tax_rate = float(po.get("tax_rate", 18))

    summary_rows = [
        [Paragraph("Subtotal:", right_style), Paragraph(f"{subtotal:,.2f}", right_style)],
    ]
    if tax_type == "CGST/SGST":
        half_rate = tax_rate / 2
        half_tax = tax_amount / 2
        summary_rows.append([Paragraph(f"CGST ({half_rate}%):", right_style), Paragraph(f"{half_tax:,.2f}", right_style)])
        summary_rows.append([Paragraph(f"SGST ({half_rate}%):", right_style), Paragraph(f"{half_tax:,.2f}", right_style)])
    else:
        summary_rows.append([Paragraph(f"IGST ({tax_rate}%):", right_style), Paragraph(f"{tax_amount:,.2f}", right_style)])
    summary_rows.append([
        Paragraph("<b>Gross Total:</b>", ParagraphStyle("gt", parent=styles["Normal"], fontSize=10, fontName="Helvetica-Bold", alignment=TA_RIGHT, textColor=PRIMARY)),
        Paragraph(f"<b>{gross_total:,.2f}</b>", ParagraphStyle("gt2", parent=styles["Normal"], fontSize=10, fontName="Helvetica-Bold", alignment=TA_RIGHT, textColor=PRIMARY))
    ])

    summary_table = Table(summary_rows, colWidths=[140*mm, 40*mm], hAlign="RIGHT")
    summary_table.setStyle(TableStyle([
        ("LINEABOVE", (0, -1), (-1, -1), 1, PRIMARY),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    elements.append(summary_table)
    elements.append(Spacer(1, 8*mm))

    # Notes
    if po.get("notes"):
        elements.append(Paragraph(f"<b>Notes:</b> {po.get('notes', '')}", small_style))
        elements.append(Spacer(1, 5*mm))

    # Signature block
    sig_data = [[
        Paragraph("Prepared By\n\n\n___________________________", center_style),
        Paragraph("Approved By\n\n\n___________________________", center_style),
        Paragraph(f"Authorized Signatory\n({company.get('authorized_signatory', '')})\n\n___________________________", center_style),
    ]]
    sig_table = Table(sig_data, colWidths=[60*mm, 60*mm, 60*mm])
    sig_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("LINEABOVE", (0, 0), (-1, 0), 0.5, colors.HexColor("#d1d5db")),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
    ]))
    elements.append(sig_table)

    def add_footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(MUTED)
        canvas.drawString(15*mm, 10*mm, f"PO: {po.get('po_id', '')} | Generated: {datetime.now().strftime('%d %b %Y %H:%M')}")
        canvas.drawRightString(A4[0] - 15*mm, 10*mm, f"Page {doc.page}")
        canvas.restoreState()

    doc.build(elements, onFirstPage=add_footer, onLaterPages=add_footer)
    return filepath, filename
