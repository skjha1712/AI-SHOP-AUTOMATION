import uuid
from datetime import timedelta
from pathlib import Path

from backend import agent
from backend.config import now, settings, ts
from backend.db import get_conn
from backend.reports import daily_summary_text, impact_report
from backend.scheduler import send_due_reminders

C = "sim:+919999900001"
OWNER = "sim:owner"
DEMO = "Bhaiya 2 kilo atta, ek Amul butter aur 5 Maggi bhej do, payment kal karunga"


def say(text, phone=C, sid=None):
    return agent.receive(phone, text, sid or uuid.uuid4().hex, profile_name="Ramesh")


def q(sql, *a):
    with get_conn() as c:
        return [dict(r) for r in c.execute(sql, a)]


def stock(sku):
    return q("SELECT stock FROM products WHERE sku=?", sku)[0]["stock"]


def last_out(phone=C):
    return q("SELECT * FROM messages WHERE phone=? AND direction='out' ORDER BY id DESC LIMIT 1", phone)[0]


def test_messy_order_updates_inventory_and_sends_gst_invoice():
    atta, butter, maggi = stock("ATTA"), stock("BUTTER"), stock("MAGGI")
    say(DEMO)
    assert (stock("ATTA"), stock("BUTTER"), stock("MAGGI")) == (atta - 2, butter - 1, maggi - 5)
    order = q("SELECT * FROM orders")[0]
    assert order["total"] == 2 * 48 + 62 + 5 * 15
    assert Path(order["invoice_path"]).exists() and Path(order["invoice_path"]).stat().st_size > 1500
    msg = last_out()
    assert "confirm" in msg["body"] and msg["media_url"].endswith(".pdf")
    assert "upi://pay" in msg["body"]
    pay = q("SELECT * FROM payments")[0]
    assert pay["status"] == "unpaid" and pay["amount"] == order["total"]


def test_gst_split_is_correct():
    from backend.tools import compute_lines
    lines, t = compute_lines([{"sku": "X", "name": "x", "hsn": "1", "unit": "kg", "qty": 2, "price": 105, "gst_rate": 5}])
    assert t["taxable"] == 200.0 and t["cgst"] == 5.0 and t["sgst"] == 5.0 and t["total"] == 210.0


def test_same_message_sid_is_processed_once():
    assert say(DEMO, sid="SM123") is True
    assert say(DEMO, sid="SM123") is False
    assert len(q("SELECT * FROM orders")) == 1


def test_near_identical_order_asks_same_order_again():
    say(DEMO)
    say(DEMO)  # forwarded again: new sid, same content
    assert len(q("SELECT * FROM orders")) == 1
    assert "Same order again" in last_out()["body"]
    say("haan")
    assert len(q("SELECT * FROM orders")) == 2


def test_near_identical_order_declined():
    say(DEMO)
    say(DEMO)
    say("nahi")
    assert len(q("SELECT * FROM orders")) == 1


def test_vague_item_asks_instead_of_guessing():
    say("woh wala biscuit bhej do")
    assert q("SELECT * FROM orders") == []
    body = last_out()["body"]
    assert "Parle-G" in body and "Good Day" in body


def test_refund_waits_for_owner_then_restocks():
    say(DEMO)
    atta = stock("ATTA")
    say("kal wala order kharab nikla, paise wapas karo")
    appr = q("SELECT * FROM approvals")[0]
    assert appr["status"] == "pending"
    assert q("SELECT status FROM orders")[0]["status"] == "confirmed"
    assert f"YES {appr['id']}" in last_out(OWNER)["body"]
    say(f"YES {appr['id']}", phone=OWNER)
    assert q("SELECT status FROM orders")[0]["status"] == "refunded"
    assert stock("ATTA") == atta + 2
    assert "refund approve" in last_out()["body"]


def test_refund_rejected_by_owner():
    say(DEMO)
    say("refund chahiye")
    say("NO", phone=OWNER)
    assert q("SELECT status FROM orders")[0]["status"] == "confirmed"
    assert q("SELECT status FROM approvals")[0]["status"] == "rejected"


def test_discount_needs_owner_and_reissues_invoice():
    say(DEMO)
    say("bhaiya thoda discount do 10%")
    assert q("SELECT discount_pct FROM orders")[0]["discount_pct"] == 0
    aid = q("SELECT id FROM approvals")[0]["id"]
    say(f"yes {aid}", phone=OWNER)
    o = q("SELECT * FROM orders")[0]
    assert o["discount_pct"] == 10 and o["total"] == round(233 * 0.9)


def test_automatic_payment_reminder_and_paid_flow():
    say(DEMO)
    assert send_due_reminders() == 0  # not due yet
    with get_conn() as c:
        c.execute("UPDATE payments SET due_at=?, next_reminder_at=?", (ts(now() - timedelta(minutes=1)),) * 2)
    assert send_due_reminders() == 1
    assert "baaki hai" in last_out()["body"]
    assert send_due_reminders() == 0  # only one reminder (MAX_REMINDERS=1)
    say("payment kar diya")
    assert q("SELECT status FROM payments")[0]["status"] == "claimed"
    oid = q("SELECT id FROM orders")[0]["id"]
    say(f"PAID {oid}", phone=OWNER)
    assert q("SELECT status FROM payments")[0]["status"] == "paid"


def test_out_of_stock_is_refused():
    say("200 maggi")
    assert q("SELECT * FROM orders") == []
    assert "stock kam" in last_out()["body"]


def test_daily_summary_and_report():
    say(DEMO)
    text = daily_summary_text()
    assert "Orders: 1" in text and "Revenue: Rs.233" in text
    r = impact_report()
    assert r["orders_handled"] == 1 and r["minutes_saved"] == settings.minutes_saved_per_order


def test_webhook_endpoint_and_dedup():
    from fastapi.testclient import TestClient
    from backend.main import app
    with TestClient(app) as client:
        form = {"MessageSid": "SMabc", "From": "whatsapp:+919811111111", "Body": DEMO, "NumMedia": "0"}
        r = client.post("/webhook", data=form)
        assert r.status_code == 200 and "<Response>" in r.text
        client.post("/webhook", data=form)  # Twilio retry
        assert len(q("SELECT * FROM orders")) == 1
        assert client.get("/api/report").json()["orders_handled"] == 1
        sim = client.post("/api/simulate", json={"text": "hi"}).json()
        assert "Namaste" in sim["replies"][0]["body"]
        inv = q("SELECT invoice_path FROM orders")[0]["invoice_path"]
        assert client.get(f"/files/invoices/{Path(inv).name}").status_code == 200
        assert client.get("/files/dukaandost.db").status_code == 404  # DB is never public
