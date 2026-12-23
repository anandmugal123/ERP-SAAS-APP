from datetime import datetime


class CompanyDTO:
    def __init__(self, data):
        self.name = data.get("name", "")
        self.address = data.get("address", "")
        self.gstin = data.get("gstin", "")
        self.email = data.get("email", "")
        self.phone = data.get("phone", "")
        self.authorized_signatory = data.get("authorized_signatory", "")

    def to_dict(self):
        return {
            "name": self.name,
            "address": self.address,
            "gstin": self.gstin,
            "email": self.email,
            "phone": self.phone,
            "authorized_signatory": self.authorized_signatory,
            "updated_at": datetime.utcnow()
        }


class SupplierDTO:
    def __init__(self, data):
        self.supplier_id = data.get("supplier_id", "")
        self.name = data.get("name", "")
        self.address = data.get("address", "")
        self.email = data.get("email", "")
        self.mobile = data.get("mobile", "")
        self.country = data.get("country", "")
        self.gst_number = data.get("gst_number", "")

    def to_dict(self):
        return {
            "supplier_id": self.supplier_id,
            "name": self.name,
            "address": self.address,
            "email": self.email,
            "mobile": self.mobile,
            "country": self.country,
            "gst_number": self.gst_number,
            "created_at": datetime.utcnow()
        }


class ProductDTO:
    def __init__(self, data):
        self.product_id = data.get("product_id", "")
        self.name = data.get("name", "")
        self.description = data.get("description", "")
        self.uom = data.get("uom", "")
        self.price = float(data.get("price", 0))
        self.min_stock = float(data.get("min_stock", 0))

    def to_dict(self):
        return {
            "product_id": self.product_id,
            "name": self.name,
            "description": self.description,
            "uom": self.uom,
            "price": self.price,
            "min_stock": self.min_stock,
            "created_at": datetime.utcnow()
        }


class POLineItemDTO:
    def __init__(self, data):
        self.line_no = int(data.get("line_no", 0))
        self.product_id = data.get("product_id", "")
        self.description = data.get("description", "")
        self.uom = data.get("uom", "")
        self.quantity = float(data.get("quantity", 0))
        self.received_qty = float(data.get("received_qty", 0))
        self.unit_price = float(data.get("unit_price", 0))

    def to_dict(self):
        return {
            "line_no": self.line_no,
            "product_id": self.product_id,
            "description": self.description,
            "uom": self.uom,
            "quantity": self.quantity,
            "received_qty": self.received_qty,
            "unit_price": self.unit_price,
            "line_total": self.quantity * self.unit_price
        }


class PurchaseOrderDTO:
    def __init__(self, data):
        self.po_id = data.get("po_id", "")
        self.supplier_id = data.get("supplier_id", "")
        self.tax_type = data.get("tax_type", "CGST/SGST")
        self.tax_rate = float(data.get("tax_rate", 18))
        self.notes = data.get("notes", "")
        self.line_items = []

    def to_dict(self, line_items, subtotal, tax_amount, gross_total):
        return {
            "po_id": self.po_id,
            "supplier_id": self.supplier_id,
            "tax_type": self.tax_type,
            "tax_rate": self.tax_rate,
            "notes": self.notes,
            "line_items": line_items,
            "subtotal": subtotal,
            "tax_amount": tax_amount,
            "gross_total": gross_total,
            "status": "OPEN",
            "created_at": datetime.utcnow()
        }
