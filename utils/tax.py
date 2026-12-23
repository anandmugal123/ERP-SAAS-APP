def calculate_tax(subtotal, tax_type, tax_rate):
    tax_amount = round(subtotal * tax_rate / 100, 2)
    gross_total = round(subtotal + tax_amount, 2)

    tax_breakdown = {}
    if tax_type == "CGST/SGST":
        half = round(tax_amount / 2, 2)
        tax_breakdown = {
            "CGST": {"rate": tax_rate / 2, "amount": half},
            "SGST": {"rate": tax_rate / 2, "amount": half}
        }
    else:
        tax_breakdown = {
            "IGST": {"rate": tax_rate, "amount": tax_amount}
        }

    return {
        "tax_amount": tax_amount,
        "gross_total": gross_total,
        "tax_breakdown": tax_breakdown
    }
