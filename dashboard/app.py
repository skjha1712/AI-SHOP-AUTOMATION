"""DukaanDost owner dashboard: live stock, orders, approvals, reports and a backup WhatsApp simulator.

Run:  streamlit run dashboard/app.py   (with the API running on API_URL)
"""
import json
import sys
from pathlib import Path

import pandas as pd
import requests
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend.config import settings  # noqa: E402
from backend.db import get_conn, init_db  # noqa: E402
from backend.reports import impact_report, summary  # noqa: E402

st.set_page_config(page_title="DukaanDost", page_icon="🛒", layout="wide")
init_db()
API = settings.api_url
SIM_CUSTOMER = "sim:+919999900001"
OWNER = settings.owner_whatsapp or "sim:owner"


def df(sql: str, *args) -> pd.DataFrame:
    with get_conn() as conn:
        return pd.read_sql_query(sql, conn, params=args)


def api(method: str, path: str, **kw):
    try:
        r = requests.request(method, f"{API}{path}", timeout=90, **kw)
        r.raise_for_status()
        return r.json()
    except requests.RequestException as e:
        st.error(f"API call failed ({path}): {e}. Is the backend running at {API}?")
        return None


def local_file(media_url: str) -> Path | None:
    if "/files/" not in (media_url or ""):
        return None
    p = (settings.data_dir / media_url.split("/files/", 1)[1]).resolve()
    return p if p.is_file() and settings.data_dir.resolve() in p.parents else None


# ------------------------------------------------------------------ header
st.title("🛒 DukaanDost — WhatsApp Shop Agent")
st.caption(f"{settings.shop_name} · GSTIN {settings.shop_gstin}")
with st.sidebar:
    st.subheader("System")
    health = None
    try:
        health = requests.get(f"{API}/health", timeout=3).json()
    except requests.RequestException:
        pass
    if health:
        st.success("Backend running")
        st.write(f"WhatsApp (Twilio): {'✅' if health['twilio'] else '⚠️ simulator only'}")
        st.write(f"Order parser: **{health['llm']}**")
        st.write(f"Voice (Sarvam): {'✅' if health['voice'] else '⚠️ not configured'}")
        st.write(f"Owner WhatsApp: {'✅' if health['owner'] else '⚠️ not set'}")
    else:
        st.error(f"Backend not reachable at {API}")
    if st.button("Run payment reminders now"):
        res = api("POST", "/api/jobs/reminders")
        if res is not None:
            st.toast(f"Reminders sent: {res['sent']}")
    if st.button("Send daily summary to owner"):
        res = api("POST", "/api/summary/send")
        if res is not None:
            st.toast("Summary sent" if res["sent"] else "Owner number not set — see Reports tab")

live, approvals_tab, chat, reports_tab, products_tab = st.tabs(
    ["📊 Live", "✅ Approvals", "💬 Chat simulator", "📈 Reports", "📦 Products"])


# ------------------------------------------------------------------ live
@st.fragment(run_every=3)
def live_view():
    s = summary()
    c = st.columns(5)
    c[0].metric("Orders today", s["orders"])
    c[1].metric("Revenue today", f"₹{s['revenue']:,.0f}")
    c[2].metric("Unpaid", f"₹{s['pending_amount']:,.0f}", f"{s['pending_payments']} orders", delta_color="off")
    c[3].metric("Pending approvals", s["pending_approvals"])
    c[4].metric("Low-stock items", len(s["low_stock"]))
    left, right = st.columns([3, 2])
    with left:
        st.subheader("Today's orders")
        orders = df("""SELECT o.id AS "#", o.created_at AS time, COALESCE(c.name, c.phone) AS customer, o.items,
                              o.total AS total, o.status, p.status AS payment, o.source, o.invoice_no
                       FROM orders o JOIN customers c ON c.id=o.customer_id LEFT JOIN payments p ON p.order_id=o.id
                       WHERE date(o.created_at)=date(?) ORDER BY o.id DESC""", s["date"])
        if orders.empty:
            st.info("No orders yet today. Send one on WhatsApp or in the Chat simulator.")
        else:
            orders["items"] = orders["items"].map(
                lambda j: ", ".join(f"{i['name']} ×{i['qty']:g}" for i in json.loads(j)))
            st.dataframe(orders, hide_index=True, width="stretch")
        st.subheader("Unpaid / claimed payments")
        unpaid = df("""SELECT p.order_id AS "#", COALESCE(c.name, c.phone) AS customer, p.amount, p.due_at,
                              p.status, p.reminders_sent
                       FROM payments p JOIN orders o ON o.id=p.order_id JOIN customers c ON c.id=o.customer_id
                       WHERE p.status IN ('unpaid','claimed') ORDER BY p.due_at""")
        st.dataframe(unpaid, hide_index=True, width="stretch")
    with right:
        st.subheader("Live stock")
        stock = df("SELECT name AS product, stock, unit, price FROM products ORDER BY stock")
        st.dataframe(stock.style.apply(
            lambda r: ["background-color: #fde2e1" if r["stock"] <= settings.low_stock_threshold else ""] * len(r), axis=1),
            hide_index=True, width="stretch", height=480)
        st.subheader("Agent activity")
        ev = df("SELECT created_at AS time, kind, phone FROM events ORDER BY id DESC LIMIT 12")
        st.dataframe(ev, hide_index=True, width="stretch")


with live:
    live_view()


# ------------------------------------------------------------------ approvals
with approvals_tab:
    @st.fragment(run_every=3)
    def approvals_view():
        pend = df("""SELECT a.id, a.kind, a.customer_phone, a.order_id, a.payload, a.created_at, o.total
                     FROM approvals a LEFT JOIN orders o ON o.id=a.order_id WHERE a.status='pending' ORDER BY a.id""")
        st.subheader("Waiting for owner")
        if pend.empty:
            st.success("Nothing waiting. Refunds and discounts will appear here (and on the owner's WhatsApp).")
        for _, a in pend.iterrows():
            payload = json.loads(a["payload"] or "{}")
            with st.container(border=True):
                st.markdown(f"**A{a['id']} · {a['kind'].upper()}** · order #{a['order_id']} · ₹{a['total']:.0f} · "
                            f"{a['customer_phone']}")
                st.caption(f"“{payload.get('text', '')}” — {a['created_at']}")
                cols = st.columns([1, 1, 2])
                pct = None
                if a["kind"] == "discount":
                    pct = cols[2].number_input("Discount %", 1.0, 50.0, float(payload.get("pct") or 5),
                                               key=f"pct{a['id']}")
                if cols[0].button("Approve", key=f"y{a['id']}", type="primary"):
                    res = api("POST", f"/api/approvals/{a['id']}/decide", json={"approve": True, "percent": pct})
                    if res:
                        st.toast(res["result"])
                if cols[1].button("Reject", key=f"n{a['id']}"):
                    res = api("POST", f"/api/approvals/{a['id']}/decide", json={"approve": False})
                    if res:
                        st.toast(res["result"])
        st.subheader("Payments claimed by customers")
        claimed = df("SELECT order_id, amount, due_at FROM payments WHERE status='claimed'")
        for _, p in claimed.iterrows():
            c1, c2 = st.columns([3, 1])
            c1.write(f"Order #{p['order_id']} · ₹{p['amount']:.0f}")
            if c2.button("Confirm paid", key=f"paid{p['order_id']}"):
                if api("POST", f"/api/orders/{int(p['order_id'])}/mark-paid"):
                    st.toast("Marked paid")
        st.subheader("History")
        st.dataframe(df("SELECT id, kind, order_id, status, decided_by, decided_at FROM approvals "
                        "WHERE status!='pending' ORDER BY id DESC LIMIT 20"), hide_index=True, width="stretch")
    approvals_view()


# ------------------------------------------------------------------ chat simulator
with chat:
    st.caption("Backup for the demo: runs the exact same agent pipeline as WhatsApp (dedup, parser, invoice, approvals).")
    who = st.radio("Chat as", [f"Customer ({SIM_CUSTOMER})", f"Owner ({OWNER})"], horizontal=True)
    phone = SIM_CUSTOMER if who.startswith("Customer") else OWNER

    @st.fragment(run_every=3)
    def chat_history():
        msgs = df("SELECT direction, body, media_url, created_at FROM messages WHERE phone=? ORDER BY id DESC LIMIT 40",
                  phone).iloc[::-1]
        box = st.container(height=480)
        for i, m in msgs.iterrows():
            with box.chat_message("user" if m["direction"] == "in" else "assistant"):
                st.write(m["body"] or "")
                for url in (m["media_url"] or "").split(","):
                    f = local_file(url)
                    if f and f.suffix == ".pdf":
                        st.download_button(f"📄 {f.name}", f.read_bytes(), f.name, "application/pdf", key=f"d{i}")
                    elif f and f.suffix in {".mp3", ".ogg", ".wav"}:
                        st.audio(str(f))
    chat_history()

    quick = st.columns(4)
    samples = ["Bhaiya 2 kilo atta, ek Amul butter aur 5 Maggi bhej do, payment kal karunga",
               "woh wala biscuit bhej do", "kal wala order kharab nikla, paise wapas karo", "payment kar diya"]
    for col, s in zip(quick, samples):
        if col.button(s[:28] + "…", key=f"q{s}", help=s):
            api("POST", "/api/simulate", json={"phone": phone, "text": s})
            st.rerun()
    text = st.chat_input("Type a WhatsApp message…")
    if text:
        api("POST", "/api/simulate", json={"phone": phone, "text": text})
        st.rerun()
    audio = st.audio_input("Or record a voice note (needs SARVAM_API_KEY)")
    if audio is not None and st.button("Send voice note"):
        api("POST", "/api/simulate/voice", files={"file": ("voice.wav", audio.getvalue(), "audio/wav")},
            data={"phone": phone})
        st.rerun()


# ------------------------------------------------------------------ reports
with reports_tab:
    r = impact_report()
    c = st.columns(4)
    c[0].metric("Orders handled", r["orders_handled"])
    c[1].metric("Hours saved", f"{r['hours_saved']:.1f}")
    c[2].metric("Avg seconds / order", r["avg_seconds_per_order"])
    c[3].metric("Duplicates stopped", r["duplicates_stopped"])
    c = st.columns(4)
    c[0].metric("Messages handled", r["messages_handled"])
    c[1].metric("Reminders sent", r["reminders_sent"])
    c[2].metric("Clarifying questions", r["clarifications_asked"])
    c[3].metric("Owner approvals", r["approvals_requested"])
    st.caption(f"Assumption: {r['assumption']}.")
    if r["orders_per_day"]:
        st.bar_chart(pd.DataFrame(r["orders_per_day"]).set_index("d"), y="n", y_label="orders", x_label="day")
    st.subheader("Daily summary (sent to owner on WhatsApp at " + settings.daily_summary_time + ")")
    res = api("GET", "/api/summary")
    if res:
        st.code(res["text"], language=None)


# ------------------------------------------------------------------ products
with products_tab:
    st.caption("Owner-only edits. Customers can never change prices from chat; discount requests need approval.")
    prods = df("SELECT sku, name, hsn, gst_rate, unit, price, stock, aliases FROM products ORDER BY name")
    edited = st.data_editor(prods, disabled=["sku", "name", "hsn", "gst_rate", "unit", "aliases"],
                            hide_index=True, width="stretch", key="prod_editor")
    if st.button("Save price / stock changes", type="primary"):
        changed = 0
        for (_, old), (_, new) in zip(prods.iterrows(), edited.iterrows()):
            if old["price"] != new["price"] or old["stock"] != new["stock"]:
                if api("POST", f"/api/products/{new['sku']}", json={"price": float(new["price"]), "stock": float(new["stock"])}):
                    changed += 1
        st.success(f"Saved {changed} product(s).")
