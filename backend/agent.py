"""DukaanDost agent: one incoming WhatsApp message in, actions + replies out.

Every message passes a duplicate check (MessageSid) and a confidence check.
Refunds and discounts always wait for the owner's YES.
"""
import json
import logging
import re
import time
from datetime import datetime, timedelta

from . import tools, voice
from .catalog import by_sku
from .config import now, settings, ts
from .db import all_products, get_conn, get_or_create_customer, log_event, mark_processed
from .messaging import log_inbound, send_whatsapp
from .parser import Parsed, parse_message

log = logging.getLogger(__name__)
CONFIRMATION_TTL_MIN = 30


def _human_time(s: str) -> str:
    dt = datetime.strptime(s, "%Y-%m-%d %H:%M:%S")
    day = "aaj" if dt.date() == now().date() else ("kal" if dt.date() == (now() + timedelta(days=1)).date() else f"{dt:%d %b}")
    return f"{day} {dt:%I:%M %p}"


def is_owner(phone: str) -> bool:
    return bool(settings.owner_whatsapp) and phone == settings.owner_whatsapp


# --------------------------------------------------------------------------- entry points

def receive(phone: str, text: str, sid: str, media_url: str | None = None, media_type: str | None = None,
            profile_name: str | None = None) -> bool:
    """Dedup by MessageSid, then process. Returns False if this exact message was already handled."""
    if not mark_processed(sid, phone):
        log_event("duplicate_blocked", phone, {"sid": sid})
        return False
    process_message(phone, text, sid, media_url, media_type, profile_name)
    return True


def process_message(phone: str, text: str, sid: str, media_url: str | None = None, media_type: str | None = None,
                    profile_name: str | None = None, audio_bytes: bytes | None = None) -> None:
    start = time.monotonic()
    text = (text or "").strip()
    source = "text"
    heard = None
    try:
        get_or_create_customer(phone, profile_name)
        is_audio = (media_type or "").startswith("audio") or audio_bytes is not None
        if is_audio:
            log_inbound(phone, "[voice note]", media_url)
            try:
                audio = audio_bytes if audio_bytes is not None else voice.download_twilio_media(media_url)
                text = voice.transcribe(audio, media_type or "audio/ogg")
                heard = text
                source = "voice"
                log_event("voice_transcribed", phone, {"transcript": text})
            except voice.VoiceError as e:
                log.warning("Voice note failed: %s", e)
                send_whatsapp(phone, "Maaf kijiye, voice note samajh nahi aaya. Kripya type karke bhej dijiye.")
                return
        elif media_url:
            log_inbound(phone, text or "[media]", media_url)
            if not text:
                send_whatsapp(phone, "Abhi main text ya voice note hi samajh pata hoon. Order type karke bhejiye.")
                return
        else:
            log_inbound(phone, text)
        if not text:
            return

        if is_owner(phone) and handle_owner_command(text):
            return

        parsed = parse_message(text)
        log_event("parsed", phone, {"text": text, "parser": parsed.parser, "intent": parsed.intent,
                                    "confidence": parsed.confidence})
        prefix = f'Suna: "{heard}"\n\n' if heard else ""

        conf = open_confirmation(phone)
        if conf:
            if parsed.intent == "yes":
                return resolve_confirmation(conf, True, phone, sid, start, profile_name)
            if parsed.intent == "no":
                return resolve_confirmation(conf, False, phone, sid, start, profile_name)
            close_confirmation(conf["id"], "expired")

        handler = {
            "order": handle_order, "refund": handle_refund, "discount": handle_discount,
            "payment_claim": handle_payment_claim,
        }.get(parsed.intent)
        if handler:
            handler(phone, parsed, text, sid=sid, source=source, start=start, name=profile_name, prefix=prefix)
        elif parsed.intent == "greeting":
            send_whatsapp(phone, prefix + f"Namaste! {settings.shop_name} mein swagat hai.\n"
                          "Order aise bhejiye: \"2 kilo atta, ek Amul butter aur 5 Maggi\".\n"
                          "Voice note bhi bhej sakte hain.")
        elif parsed.intent in {"yes", "no"}:
            send_whatsapp(phone, prefix + "Ji, bataiye kya chahiye? Items aur quantity likh dijiye.")
        else:
            send_whatsapp(phone, prefix + "Maaf kijiye, samajh nahi aaya. Order aise bhejiye: "
                          "\"2 kilo atta, 5 Maggi\". Kuch aur ho to shop owner jaldi reply karenge.")
            log_event("not_understood", phone, {"text": text})
    except Exception:
        log.exception("Failed to process message %s", sid)
        send_whatsapp(phone, "Maaf kijiye, abhi kuch gadbad ho gayi. Thodi der mein dobara try kijiye.")


# --------------------------------------------------------------------------- orders

def clarification_question(p: Parsed) -> str:
    if p.clarification_question:
        return p.clarification_question
    products = all_products()
    parts = []
    for a in p.ambiguous:
        names = [by_sku(s, products)["name"] for s in a["options"]]
        parts.append(f"\"{a['said']}\" mein kaunsa chahiye? " + ", ".join(names[:-1]) + f" ya {names[-1]}?" if len(names) > 1
                     else f"\"{a['said']}\" thoda clear kijiye.")
    if p.unknown:
        parts.append("Yeh samajh nahi aaya / hamare paas nahi hai: " + ", ".join(f"\"{u}\"" for u in p.unknown)
                     + ". Thoda clear likh dijiye.")
    if not parts:
        got = ", ".join(f"{by_sku(i['sku'], products)['name']} x {i['qty']:g}" for i in p.items)
        parts.append(f"Confirm kar dijiye, aapko yeh chahiye: {got}? Sahi items aur quantity dobara likh dijiye.")
    return "\n".join(parts)


def find_recent_duplicate(phone: str, fp: str) -> dict | None:
    since = ts(now() - timedelta(minutes=settings.duplicate_window_minutes))
    with get_conn() as conn:
        row = conn.execute(
            """SELECT o.id FROM orders o JOIN customers c ON c.id=o.customer_id
               WHERE c.phone=? AND o.fingerprint=? AND o.status='confirmed' AND o.created_at>=?
               ORDER BY o.id DESC LIMIT 1""", (phone, fp, since)).fetchone()
    return tools.get_order(row["id"]) if row else None


def handle_order(phone, parsed: Parsed, text, sid=None, source="text", start=None, name=None, prefix=""):
    if parsed.needs_clarification:
        send_whatsapp(phone, prefix + clarification_question(parsed))
        log_event("clarification_asked", phone, {"text": text, "unknown": parsed.unknown,
                                                 "ambiguous": [a["said"] for a in parsed.ambiguous],
                                                 "confidence": parsed.confidence})
        if parsed.unknown:
            tools.notify_owner(f"FYI: {phone.replace('whatsapp:', '')} ne maanga: \"{text}\". "
                               f"Ye items catalog mein nahi mile: {', '.join(parsed.unknown)}. Customer se pooch liya hai.")
        return
    shortages = tools.check_stock(parsed.items)
    if shortages:
        return reply_shortage(phone, shortages, prefix)
    dup = find_recent_duplicate(phone, tools.fingerprint(parsed.items))
    if dup:
        payload = {"items": parsed.items, "payment_terms": parsed.payment_terms, "text": text, "source": source,
                   "sid": sid, "previous_order": dup["id"]}
        with get_conn() as conn:
            conn.execute("INSERT INTO confirmations(phone, kind, payload, created_at) VALUES (?,?,?,?)",
                         (phone, "duplicate_order", json.dumps(payload, ensure_ascii=False), ts()))
        mins = max(1, int((now() - datetime.strptime(dup["created_at"], "%Y-%m-%d %H:%M:%S")).total_seconds() // 60))
        send_whatsapp(phone, prefix + f"Yahi order aapne {mins} min pehle bhi diya tha (Order #{dup['id']}, Rs.{dup['total']:.0f}).\n"
                      "Same order again? Dobara chahiye to \"haan\" likhiye, warna \"nahi\".")
        log_event("duplicate_confirm_asked", phone, {"previous_order": dup["id"]})
        return
    finalize_order(phone, parsed.items, parsed.payment_terms, text, sid, source, start, name, prefix)


def reply_shortage(phone, shortages, prefix=""):
    lines = [f"- {s['name']}: sirf {s['available']:g} {s['unit']} bacha hai (aapne {s['wanted']:g} maange)" for s in shortages]
    send_whatsapp(phone, prefix + "Maaf kijiye, stock kam hai:\n" + "\n".join(lines) +
                  "\nKam quantity chalegi to naya order bhej dijiye.")
    log_event("stock_short", phone, {"shortages": shortages})
    tools.low_stock_alert([s["sku"] for s in shortages])


def finalize_order(phone, items, payment_terms, text, sid, source, start, name, prefix=""):
    elapsed = int((time.monotonic() - start) * 1000) if start else None
    try:
        order = tools.create_order(phone, items, payment_terms, message_id=sid, raw_text=text, source=source,
                                   customer_name=name, processing_ms=elapsed)
    except tools.StockError as e:
        return reply_shortage(phone, e.shortages, prefix)
    pdf = tools.generate_invoice(order)
    order = tools.get_order(order["id"])
    msg = (prefix + f"Order #{order['id']} confirm ho gaya!\n{tools.order_summary_text(order)}\n"
           f"Total: Rs.{order['total']:.0f} (GST incl.)\n"
           f"Payment due: {_human_time(order['due_at'])}\n"
           f"GST invoice {order['invoice_no']} attached hai. Dhanyavaad!")
    upi = tools.upi_link(order["total"], order)
    if upi:
        msg += f"\nUPI se pay karein: {upi}"
    send_whatsapp(phone, msg, [pdf])
    if source == "voice":
        audio = voice.synthesize(f"Dhanyavaad! Aapka order number {order['id']} confirm ho gaya hai. "
                                 f"Total {order['total']:.0f} rupaye. Invoice bhej diya hai.")
        if audio:
            send_whatsapp(phone, "Voice reply", [audio])
    tools.low_stock_alert([i["sku"] for i in items])


# --------------------------------------------------------------------------- confirmations

def open_confirmation(phone: str) -> dict | None:
    since = ts(now() - timedelta(minutes=CONFIRMATION_TTL_MIN))
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM confirmations WHERE phone=? AND status='open' AND created_at>=? "
                           "ORDER BY id DESC LIMIT 1", (phone, since)).fetchone()
    return dict(row) if row else None


def close_confirmation(conf_id: int, status: str) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE confirmations SET status=? WHERE id=?", (status, conf_id))


def resolve_confirmation(conf: dict, accepted: bool, phone: str, sid: str, start, name) -> None:
    close_confirmation(conf["id"], "accepted" if accepted else "declined")
    payload = json.loads(conf["payload"])
    if not accepted:
        send_whatsapp(phone, "Theek hai, dobara order nahi banaya. Pehla order hi chalega.")
        log_event("duplicate_prevented", phone, {"previous_order": payload.get("previous_order")})
        return
    shortages = tools.check_stock(payload["items"])
    if shortages:
        return reply_shortage(phone, shortages)
    finalize_order(phone, payload["items"], payload["payment_terms"], payload["text"], sid,
                   payload.get("source", "text"), start, name)


# --------------------------------------------------------------------------- refunds / discounts (owner approval)

def _target_order(phone: str, parsed: Parsed, statuses=("confirmed",)) -> dict | None:
    if parsed.order_ref:
        o = tools.get_order(parsed.order_ref)
        if o and o["phone"] == phone and o["status"] in statuses:
            return o
    return tools.latest_order_for(phone, statuses)


def _create_approval(kind: str, phone: str, order: dict, payload: dict) -> int | None:
    with get_conn() as conn:
        exists = conn.execute("SELECT id FROM approvals WHERE kind=? AND order_id=? AND status='pending'",
                              (kind, order["id"])).fetchone()
        if exists:
            return None
        cur = conn.execute("INSERT INTO approvals(kind, customer_phone, order_id, payload, created_at) VALUES (?,?,?,?,?)",
                           (kind, phone, order["id"], json.dumps(payload, ensure_ascii=False), ts()))
        log_event("approval_requested", phone, {"approval_id": cur.lastrowid, "kind": kind, "order_id": order["id"]}, conn=conn)
        return cur.lastrowid


def handle_refund(phone, parsed: Parsed, text, prefix="", **_):
    order = _target_order(phone, parsed)
    if not order:
        return send_whatsapp(phone, prefix + "Aapka koi order nahi mila jiska refund ho sake. Order number bata dijiye.")
    aid = _create_approval("refund", phone, order, {"text": text})
    if aid is None:
        return send_whatsapp(phone, prefix + f"Order #{order['id']} ki refund request pehle se owner ke paas hai. Thoda intezaar kijiye.")
    tools.notify_owner(f"REFUND request A{aid}\nCustomer: {order.get('customer_name') or ''} {phone.replace('whatsapp:', '')}\n"
                       f"Order #{order['id']} - Rs.{order['total']:.0f}\nMessage: \"{text}\"\n"
                       f"Reply YES {aid} to approve or NO {aid} to reject.")
    send_whatsapp(phone, prefix + f"Order #{order['id']} ki refund request owner ko bhej di hai. "
                  "Approve hote hi aapko bata denge.")


def handle_discount(phone, parsed: Parsed, text, prefix="", **_):
    order = _target_order(phone, parsed)
    if not order or order.get("payment_status") not in {"unpaid", "claimed"}:
        return send_whatsapp(phone, prefix + "Discount aapke unpaid order par hi mil sakta hai. Pehle order dijiye, "
                             "phir owner se pooch kar batayenge.")
    aid = _create_approval("discount", phone, order, {"text": text, "pct": parsed.discount_pct})
    if aid is None:
        return send_whatsapp(phone, prefix + "Aapki discount request pehle se owner ke paas hai.")
    asked = f"{parsed.discount_pct:g}%" if parsed.discount_pct else "amount not specified"
    tools.notify_owner(f"DISCOUNT request A{aid}\nCustomer: {phone.replace('whatsapp:', '')}\n"
                       f"Order #{order['id']} - Rs.{order['total']:.0f} (asked: {asked})\nMessage: \"{text}\"\n"
                       f"Reply YES {aid} <percent> (e.g. YES {aid} 5) or NO {aid}.")
    send_whatsapp(phone, prefix + "Aapki request owner ko bhej di hai. Unke approve karne par naya bill bhej denge.")


def decide_approval(approval_id: int, approve: bool, pct: float | None = None, by: str = "owner") -> str:
    """Apply the owner's decision. Returns a short status message for the owner."""
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
    if row is None:
        return f"Approval A{approval_id} nahi mila."
    a = dict(row)
    if a["status"] != "pending":
        return f"A{approval_id} pehle hi {a['status']} hai."
    payload = json.loads(a["payload"] or "{}")
    phone = a["customer_phone"]
    if approve and a["kind"] == "discount":
        pct = pct if pct is not None else payload.get("pct")
        if not pct or not (0 < pct <= 50):
            return f"Kitna discount dena hai? Reply: YES {approval_id} <percent> (1-50)."
    with get_conn() as conn:
        cur = conn.execute("UPDATE approvals SET status=?, decided_at=?, decided_by=? WHERE id=? AND status='pending'",
                           ("approved" if approve else "rejected", ts(), by, approval_id))
        if cur.rowcount != 1:
            return f"A{approval_id} pehle hi decide ho chuka hai."
        log_event("approval_decided", phone, {"approval_id": approval_id, "approved": approve, "by": by}, conn=conn)
    order_id = a["order_id"]
    if a["kind"] == "refund":
        if approve:
            o = tools.refund_order(order_id)
            send_whatsapp(phone, f"Aapka refund approve ho gaya. Order #{order_id}, Rs.{o['total']:.0f}. "
                          "Paise jaldi wapas mil jayenge.")
            return f"Refund A{approval_id} approved. Order #{order_id} refunded, stock wapas add."
        send_whatsapp(phone, f"Maaf kijiye, order #{order_id} ka refund approve nahi hua. "
                      f"Zyada jaankari ke liye shop se baat karein: {settings.shop_phone}")
        return f"Refund A{approval_id} rejected."
    if a["kind"] == "discount":
        if approve:
            o = tools.apply_discount(order_id, float(pct))
            send_whatsapp(phone, f"Owner ne {float(pct):g}% discount approve kar diya! Order #{order_id} ka naya total: "
                          f"Rs.{o['total']:.0f}. Naya invoice attached hai.", [o["invoice_path"]])
            return f"Discount A{approval_id} approved ({float(pct):g}%). New total Rs.{o['total']:.0f}."
        send_whatsapp(phone, f"Maaf kijiye, order #{order_id} par discount possible nahi hai.")
        return f"Discount A{approval_id} rejected."
    return "Unknown approval type."


# --------------------------------------------------------------------------- payments

def handle_payment_claim(phone, parsed: Parsed, text, prefix="", **_):
    with get_conn() as conn:
        row = conn.execute(
            """SELECT p.order_id, p.amount FROM payments p JOIN orders o ON o.id=p.order_id JOIN customers c ON c.id=o.customer_id
               WHERE c.phone=? AND p.status='unpaid' AND (? IS NULL OR p.order_id=?) ORDER BY p.due_at LIMIT 1""",
            (phone, parsed.order_ref, parsed.order_ref)).fetchone()
        if row:
            conn.execute("UPDATE payments SET status='claimed' WHERE order_id=?", (row["order_id"],))
            log_event("payment_claimed", phone, {"order_id": row["order_id"]}, conn=conn)
    if not row:
        return send_whatsapp(phone, prefix + "Shukriya! Aapka koi payment baaki nahi dikh raha.")
    tools.notify_owner(f"PAYMENT claimed: {phone.replace('whatsapp:', '')} says order #{row['order_id']} "
                       f"(Rs.{row['amount']:.0f}) is paid. Check and reply PAID {row['order_id']} to confirm.")
    send_whatsapp(phone, prefix + f"Shukriya! Order #{row['order_id']} ka payment owner verify karke confirm kar denge.")


# --------------------------------------------------------------------------- owner commands

OWNER_DECISION = re.compile(r"^\s*(yes|haan|ha|approve|ok|no|nahi|reject)\b\s*(?:a|#)?\s*(\d+)?(?:\s+(\d+(?:\.\d+)?)\s*%?)?\s*$", re.I)
OWNER_PAID = re.compile(r"^\s*paid\s*#?\s*(\d+)\s*$", re.I)


def handle_owner_command(text: str) -> bool:
    """Returns True if the text was an owner command (so it is not treated as a customer order)."""
    owner = settings.owner_whatsapp
    t = text.strip().lower()
    if t in {"summary", "report", "hisaab", "hisab"}:
        from .reports import daily_summary_text
        send_whatsapp(owner, daily_summary_text())
        return True
    m = OWNER_PAID.match(t)
    if m:
        o = tools.mark_paid(int(m.group(1)), by="owner")
        if o:
            send_whatsapp(owner, f"Order #{o['id']} paid mark ho gaya.")
            send_whatsapp(o["phone"], f"Order #{o['id']} ka payment Rs.{o['amount_due']:.0f} mil gaya. Dhanyavaad!")
        else:
            send_whatsapp(owner, f"Order #{m.group(1)} ka koi unpaid payment nahi mila.")
        return True
    m = OWNER_DECISION.match(t)
    if not m:
        return False
    approve = m.group(1) in {"yes", "haan", "ha", "approve", "ok"}
    aid = int(m.group(2)) if m.group(2) else None
    if aid is None:
        if open_confirmation(owner):  # owner is also testing as a customer: let "haan" answer that
            return False
        with get_conn() as conn:
            pending = conn.execute("SELECT id FROM approvals WHERE status='pending' ORDER BY id DESC").fetchall()
        if not pending:
            return False
        if len(pending) > 1:
            send_whatsapp(owner, "Kai requests pending hain: " + ", ".join(f"A{r['id']}" for r in pending) +
                          ". Reply YES <id> ya NO <id>.")
            return True
        aid = pending[0]["id"]
    pct = float(m.group(3)) if m.group(3) else None
    send_whatsapp(owner, decide_approval(aid, approve, pct, by="owner-whatsapp"))
    return True
