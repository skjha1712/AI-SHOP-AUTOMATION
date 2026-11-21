"""GST tax invoice PDF (ReportLab). Intra-state supply, so GST is split into CGST + SGST."""
import secrets
from datetime import datetime

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .config import settings

ONES = ["", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Ten", "Eleven", "Twelve",
        "Thirteen", "Fourteen", "Fifteen", "Sixteen", "Seventeen", "Eighteen", "Nineteen"]
TENS = ["", "", "Twenty", "Thirty", "Forty", "Fifty", "Sixty", "Seventy", "Eighty", "Ninety"]


def _words(n: int) -> str:
    if n < 20:
        return ONES[n]
    if n < 100:
        return (TENS[n // 10] + " " + ONES[n % 10]).strip()
    if n < 1000:
        return (ONES[n // 100] + " Hundred " + _words(n % 100)).strip()
    for div, name in ((10**7, "Crore"), (10**5, "Lakh"), (1000, "Thousand")):
        if n >= div:
            return (_words(n // div) + f" {name} " + _words(n % div)).strip()
    return ""


def amount_in_words(amount: float) -> str:
    rupees, paise = int(amount), round((amount - int(amount)) * 100)
    out = f"Rupees {_words(rupees) or 'Zero'}"
    if paise:
        out += f" and {_words(paise)} Paise"
    return out + " Only"


def invoice_number(order_id: int, created_at: str) -> str:
    year = created_at[:4]
    return f"DD/{year}/{order_id:05d}"


def generate_invoice_pdf(order: dict, lines: list[dict], totals: dict, customer: dict, due_at: str | None) -> str:
    settings.invoice_dir.mkdir(parents=True, exist_ok=True)
    inv_no = order["invoice_no"]
    # random suffix: the file is publicly reachable through the webhook tunnel
    path = settings.invoice_dir / f"{inv_no.replace('/', '-')}-{secrets.token_hex(6)}.pdf"
    styles = getSampleStyleSheet()
    small = ParagraphStyle("small", parent=styles["Normal"], fontSize=8.5, leading=11)
    h = ParagraphStyle("h", parent=styles["Title"], fontSize=16, spaceAfter=2)
    doc = SimpleDocTemplate(str(path), pagesize=A4, leftMargin=14 * mm, rightMargin=14 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm, title=f"Tax Invoice {inv_no}")
    s = settings
    created = datetime.strptime(order["created_at"], "%Y-%m-%d %H:%M:%S")
    story = [
        Paragraph("TAX INVOICE", h),
        Spacer(1, 4),
        Table([[
            Paragraph(f"<b>{s.shop_name}</b><br/>{s.shop_address}<br/>GSTIN: <b>{s.shop_gstin}</b><br/>"
                      f"State: {s.shop_state} (Code {s.shop_state_code})<br/>Phone: {s.shop_phone}", small),
            Paragraph(f"Invoice No: <b>{inv_no}</b><br/>Invoice Date: {created:%d-%b-%Y %I:%M %p}<br/>"
                      f"Order Ref: #{order['id']}<br/>Place of Supply: {s.shop_state} ({s.shop_state_code})<br/>"
                      f"Reverse Charge: No", small),
        ]], colWidths=[100 * mm, 82 * mm], style=[("VALIGN", (0, 0), (-1, -1), "TOP"),
                                                  ("BOX", (0, 0), (-1, -1), 0.5, colors.grey),
                                                  ("LINEAFTER", (0, 0), (0, 0), 0.5, colors.grey)]),
        Spacer(1, 6),
        Table([[Paragraph(f"<b>Bill To:</b> {customer.get('name') or 'Customer'} &nbsp; | &nbsp; "
                          f"WhatsApp: {customer['phone'].replace('whatsapp:', '')} &nbsp; | &nbsp; Unregistered (B2C)", small)]],
              colWidths=[182 * mm], style=[("BOX", (0, 0), (-1, -1), 0.5, colors.grey)]),
        Spacer(1, 8),
    ]
    header = ["#", "Item", "HSN", "Qty", "Rate", "Taxable", "GST%", "CGST", "SGST", "Amount"]
    rows = [header]
    for i, ln in enumerate(lines, 1):
        rows.append([
            i, Paragraph(ln["name"], small), ln["hsn"], f"{ln['qty']:g} {ln['unit']}", f"{ln['price']:.2f}",
            f"{ln['taxable']:.2f}", f"{ln['gst_rate']:g}%", f"{ln['cgst']:.2f}", f"{ln['sgst']:.2f}", f"{ln['amount']:.2f}",
        ])
    rows.append(["", "Total", "", "", "", f"{totals['taxable']:.2f}", "", f"{totals['cgst']:.2f}",
                 f"{totals['sgst']:.2f}", f"{totals['gross']:.2f}"])
    t = Table(rows, colWidths=[7 * mm, 52 * mm, 13 * mm, 18 * mm, 15 * mm, 18 * mm, 12 * mm, 15 * mm, 15 * mm, 17 * mm],
              repeatRows=1)
    t.setStyle(TableStyle([
        ("FONT", (0, 0), (-1, -1), "Helvetica", 8.5),
        ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8.5),
        ("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 8.5),
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#E8EEF7")),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
        ("ALIGN", (3, 1), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
    ]))
    story += [t, Spacer(1, 8)]

    summary = [["Taxable value", f"Rs. {totals['taxable']:.2f}"],
               ["CGST", f"Rs. {totals['cgst']:.2f}"],
               ["SGST", f"Rs. {totals['sgst']:.2f}"]]
    if order.get("discount_pct"):
        summary.insert(0, ["Discount applied", f"{order['discount_pct']:g}% (Rs. {totals['discount']:.2f})"])
    if abs(totals["round_off"]) >= 0.005:
        summary.append(["Round off", f"Rs. {totals['round_off']:+.2f}"])
    summary.append(["Grand Total", f"Rs. {totals['total']:.2f}"])
    st = Table(summary, colWidths=[40 * mm, 40 * mm], hAlign="RIGHT")
    st.setStyle(TableStyle([("FONT", (0, 0), (-1, -1), "Helvetica", 9),
                            ("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 10),
                            ("ALIGN", (1, 0), (1, -1), "RIGHT"),
                            ("LINEABOVE", (0, -1), (-1, -1), 0.6, colors.black)]))
    story += [st, Spacer(1, 4), Paragraph(f"<b>Amount in words:</b> {amount_in_words(totals['total'])}", small),
              Spacer(1, 6)]
    pay = f"Payment due: <b>{datetime.strptime(due_at, '%Y-%m-%d %H:%M:%S'):%d-%b-%Y %I:%M %p}</b>" if due_at else ""
    if s.shop_upi_id:
        pay += f" &nbsp; | &nbsp; Pay by UPI: <b>{s.shop_upi_id}</b>"
    if pay:
        story.append(Paragraph(pay, small))
    story += [Spacer(1, 18),
              Paragraph(f"For <b>{s.shop_name}</b><br/><br/>Authorised Signatory", small),
              Spacer(1, 10),
              Paragraph("Prices are inclusive of GST. This is a computer-generated invoice by DukaanDost.",
                        ParagraphStyle("f", parent=small, textColor=colors.grey))]
    doc.build(story)
    return str(path)
