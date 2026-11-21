"""The agent's actions, written as plain functions."""
import json
from datetime import timedelta
from urllib.parse import quote, urlencode

from . import catalog
from .config import now, settings, ts
from .db import all_products, get_conn, get_or_create_customer, log_event
from .invoice import generate_invoice_pdf, invoice_number
from .messaging import send_whatsapp


class StockError(RuntimeError):
    def __init__(self, shortages: list[dict]):
        super().__init__("insufficient stock")
        self.shortages = shortages


def fingerprint(items: list[dict]) -> str:
    return "|".join(f"{i['sku']}:{float(i['qty']):g}" for i in sorted(items, key=lambda i: i["sku"]))


def compute_lines(items: list[dict], discount_pct: float = 0) -> tuple[list[dict], dict]:
    """Price lines from an order snapshot. Prices are GST-inclusive; tax is back-calculated."""
    factor = 1 - (discount_pct or 0) / 100
    lines, t = [], {"taxable": 0.0, "cgst": 0.0, "sgst": 0.0, "gross": 0.0, "discount": 0.0}
    for it in items:
        list_amount = it["price"] * it["qty"]
        gross = round(list_amount * factor, 2)
        taxable = round(gross / (1 + it["gst_rate"] / 100), 2)
        tax = round(gross - taxable, 2)
        cgst = round(tax / 2, 2)
        sgst = round(tax - cgst, 2)
        lines.append({**it, "taxable": taxable, "cgst": cgst, "sgst": sgst, "amount": gross})
        t["taxable"] += taxable
        t["cgst"] += cgst
        t["sgst"] += sgst
        t["gross"] += gross
        t["discount"] += list_amount - gross
    t = {k: round(v, 2) for k, v in t.items()}
    t["total"] = float(round(t["gross"]))
    t["round_off"] = round(t["total"] - t["gross"], 2)
    return lines, t


def check_stock(items: list[dict]) -> list[dict]:
    """Returns shortages: [{sku, name, wanted, available}] (empty list = all available)."""
    products = {p["sku"]: p for p in all_products()}
    out = []
    for it in items:
        p = products[it["sku"]]
        if p["stock"] < it["qty"]:
            out.append({"sku": p["sku"], "name": p["name"], "wanted": it["qty"], "available": p["stock"], "unit": p["unit"]})
    return out


def due_at_for(terms: dict) -> str:
    if settings.demo_payment_due_minutes > 0:
        return ts(now() + timedelta(minutes=settings.demo_payment_due_minutes))
    if terms.get("type") == "immediate":
        return ts()
    days = terms.get("days")
    return ts(now() + timedelta(days=days if days is not None else settings.default_credit_days))


def create_order(phone: str, items: list[dict], payment_terms: dict, message_id: str | None = None,
                 raw_text: str = "", source: str = "text", customer_name: str | None = None,
                 processing_ms: int | None = None) -> dict:
    """Save the order, reduce stock atomically and create the payment record."""
    products = {p["sku"]: p for p in all_products()}
    snapshot = [{"sku": i["sku"], "name": products[i["sku"]]["name"], "hsn": products[i["sku"]]["hsn"],
                 "unit": products[i["sku"]]["unit"], "qty": i["qty"], "price": products[i["sku"]]["price"],
                 "gst_rate": products[i["sku"]]["gst_rate"]} for i in items]
    _, totals = compute_lines(snapshot)
    with get_conn() as conn:
        shortages = []
        for it in items:
            cur = conn.execute("UPDATE products SET stock = stock - ?, updated_at=? WHERE sku=? AND stock >= ?",
                               (it["qty"], ts(), it["sku"], it["qty"]))
            if cur.rowcount != 1:
                p = products[it["sku"]]
                shortages.append({"sku": p["sku"], "name": p["name"], "wanted": it["qty"], "available": p["stock"], "unit": p["unit"]})
        if shortages:
            conn.rollback()
            raise StockError(shortages)
        cust = get_or_create_customer(phone, customer_name, conn=conn)
        created = ts()
        cur = conn.execute(
            """INSERT INTO orders(customer_id, items, taxable_total, tax_total, total, status, message_id, fingerprint,
                                  raw_text, source, processing_ms, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (cust["id"], json.dumps(snapshot, ensure_ascii=False), totals["taxable"], totals["cgst"] + totals["sgst"],
             totals["total"], "confirmed", message_id, fingerprint(items), raw_text, source, processing_ms, created))
        order_id = cur.lastrowid
        conn.execute("UPDATE orders SET invoice_no=? WHERE id=?", (invoice_number(order_id, created), order_id))
        due = due_at_for(payment_terms)
        conn.execute("INSERT INTO payments(order_id, amount, due_at, next_reminder_at) VALUES (?,?,?,?)",
                     (order_id, totals["total"], due, due))
        log_event("order_created", phone, {"order_id": order_id, "total": totals["total"], "source": source}, conn=conn)
    return get_order(order_id)


def get_order(order_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            """SELECT o.*, c.phone, c.name AS customer_name, p.due_at, p.status AS payment_status, p.amount AS amount_due
               FROM orders o JOIN customers c ON c.id=o.customer_id LEFT JOIN payments p ON p.order_id=o.id
               WHERE o.id=?""", (order_id,)).fetchone()
    if row is None:
        return None
    d = dict(row)
    d["items"] = json.loads(d["items"])
    return d


def generate_invoice(order: dict) -> str:
    """GST invoice PDF for an order; stores and returns the file path."""
    lines, totals = compute_lines(order["items"], order.get("discount_pct") or 0)
    path = generate_invoice_pdf(order, lines, totals, {"phone": order["phone"], "name": order.get("customer_name")},
                                order.get("due_at"))
    with get_conn() as conn:
        conn.execute("UPDATE orders SET invoice_path=? WHERE id=?", (path, order["id"]))
    return path


def upi_link(amount: float, order: dict) -> str | None:
    if not settings.shop_upi_id:
        return None
    q = urlencode({"pa": settings.shop_upi_id, "pn": settings.shop_name, "am": f"{amount:.2f}", "cu": "INR",
                   "tn": f"Order {order['invoice_no']}"}, quote_via=quote)
    return f"upi://pay?{q}"


def schedule_reminder(order_id: int, due_at: str) -> None:
    """Store when to chase payment (the scheduler picks it up)."""
    with get_conn() as conn:
        conn.execute("UPDATE payments SET due_at=?, next_reminder_at=? WHERE order_id=?", (due_at, due_at, order_id))


def order_summary_text(order: dict) -> str:
    lines = [f"- {i['name']} x {i['qty']:g} = Rs.{i['price'] * i['qty']:.0f}" for i in order["items"]]
    return "\n".join(lines)


def latest_order_for(phone: str, statuses=("confirmed",)) -> dict | None:
    with get_conn() as conn:
        row = conn.execute(
            f"""SELECT o.id FROM orders o JOIN customers c ON c.id=o.customer_id
                WHERE c.phone=? AND o.status IN ({','.join('?' * len(statuses))}) ORDER BY o.id DESC LIMIT 1""",
            (phone, *statuses)).fetchone()
    return get_order(row["id"]) if row else None


def refund_order(order_id: int) -> dict:
    """Mark refunded and put the items back in stock."""
    order = get_order(order_id)
    with get_conn() as conn:
        for it in order["items"]:
            conn.execute("UPDATE products SET stock = stock + ?, updated_at=? WHERE sku=?", (it["qty"], ts(), it["sku"]))
        conn.execute("UPDATE orders SET status='refunded' WHERE id=?", (order_id,))
        conn.execute("UPDATE payments SET status='refunded' WHERE order_id=?", (order_id,))
        log_event("refund_done", order["phone"], {"order_id": order_id, "amount": order["total"]}, conn=conn)
    return get_order(order_id)


def apply_discount(order_id: int, pct: float) -> dict:
    order = get_order(order_id)
    _, totals = compute_lines(order["items"], pct)
    with get_conn() as conn:
        conn.execute("UPDATE orders SET discount_pct=?, taxable_total=?, tax_total=?, total=? WHERE id=?",
                     (pct, totals["taxable"], totals["cgst"] + totals["sgst"], totals["total"], order_id))
        conn.execute("UPDATE payments SET amount=? WHERE order_id=?", (totals["total"], order_id))
        log_event("discount_applied", order["phone"], {"order_id": order_id, "pct": pct}, conn=conn)
    order = get_order(order_id)
    generate_invoice(order)
    return get_order(order_id)


def mark_paid(order_id: int, by: str = "owner") -> dict | None:
    with get_conn() as conn:
        cur = conn.execute("UPDATE payments SET status='paid', paid_at=? WHERE order_id=? AND status IN ('unpaid','claimed')",
                           (ts(), order_id))
        if cur.rowcount:
            log_event("payment_confirmed", None, {"order_id": order_id, "by": by}, conn=conn)
    return get_order(order_id) if cur.rowcount else None


def notify_owner(text: str) -> None:
    if settings.owner_whatsapp:
        send_whatsapp(settings.owner_whatsapp, text)


def low_stock_alert(skus: list[str]) -> None:
    low = [p for p in all_products() if p["sku"] in skus and p["stock"] <= settings.low_stock_threshold]
    if low:
        notify_owner("Low stock alert: " + ", ".join(f"{p['name']} ({p['stock']:g} {p['unit']} left)" for p in low))


def product_names(skus: list[str]) -> list[str]:
    products = all_products()
    return [catalog.by_sku(s, products)["name"] for s in skus if catalog.by_sku(s, products)]
