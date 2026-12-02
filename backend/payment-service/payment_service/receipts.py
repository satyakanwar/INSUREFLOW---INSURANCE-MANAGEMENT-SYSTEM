"""PDF payment receipts."""

import io

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

from .models import Payment


def receipt_pdf(p: Payment) -> bytes:
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=A4)
    w, h = A4
    c.setFillColor(colors.HexColor("#0b5d63"))
    c.rect(0, h - 30 * mm, w, 30 * mm, fill=1, stroke=0)
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 18)
    c.drawString(20 * mm, h - 18 * mm, "InsureFlow - Payment Receipt")
    c.setFillColor(colors.black)
    c.setFont("Helvetica", 11)
    rows = [
        ("Receipt / payment no.", p.payment_no),
        ("Description", p.description),
        ("Amount", f"INR {p.amount:,.2f}"),
        ("Refunded", f"INR {p.refunded_amount:,.2f}"),
        ("Status", p.status),
        ("Paid on (UTC)", p.verified_at.strftime("%d %b %Y %H:%M") if p.verified_at else "-"),
        ("Provider", p.provider),
        ("Provider order", p.provider_order_id),
        ("Provider payment", p.provider_payment_id or "-"),
    ]
    y = h - 45 * mm
    for label, value in rows:
        c.setFont("Helvetica-Bold", 10)
        c.drawString(20 * mm, y, label)
        c.setFont("Helvetica", 10)
        c.drawString(70 * mm, y, str(value)[:90])
        y -= 8 * mm
    c.setFont("Helvetica-Oblique", 8)
    c.setFillColor(colors.grey)
    c.drawString(20 * mm, 20 * mm, "Computer-generated receipt from a development system using a mock payment provider. Not a tax invoice.")
    c.showPage()
    c.save()
    return buf.getvalue()
