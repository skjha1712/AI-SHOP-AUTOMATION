"""Daily summary and hours-saved report."""
from datetime import date

from .config import now, settings, ts
from .db import get_conn, log_event


def summary(day: date | None = None) -> dict:
    day = day or now().date()
    d = day.isoformat()
    with get_conn() as conn:
        o = conn.execute("""SELECT COUNT(*) n, COALESCE(SUM(total),0) revenue, COALESCE(SUM(tax_total),0) gst,
                                   SUM(source='voice') voice
                            FROM orders WHERE status='confirmed' AND date(created_at)=?""", (d,)).fetchone()
        pend = conn.execute("SELECT COUNT(*) n, COALESCE(SUM(amount),0) amt FROM payments WHERE status IN ('unpaid','claimed')").fetchone()
        overdue = conn.execute("SELECT COUNT(*) n FROM payments WHERE status='unpaid' AND due_at<=?", (ts(),)).fetchone()
        collected = conn.execute("SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='paid' AND date(paid_at)=?", (d,)).fetchone()[0]
        low = conn.execute("SELECT name, stock, unit FROM products WHERE stock<=? ORDER BY stock", (settings.low_stock_threshold,)).fetchall()
        ev = dict(conn.execute("SELECT kind, COUNT(*) FROM events WHERE date(created_at)=? GROUP BY kind", (d,)).fetchall())
        approvals = conn.execute("SELECT COUNT(*) FROM approvals WHERE status='pending'").fetchone()[0]
    return {
        "date": d, "orders": o["n"], "revenue": round(o["revenue"], 2), "gst_collected": round(o["gst"], 2),
        "voice_orders": o["voice"] or 0, "pending_payments": pend["n"], "pending_amount": round(pend["amt"], 2),
        "overdue_payments": overdue["n"], "collected_today": round(collected, 2),
        "low_stock": [dict(r) for r in low], "pending_approvals": approvals,
        "reminders_sent": ev.get("reminder_sent", 0), "duplicates_stopped": ev.get("duplicate_blocked", 0) + ev.get("duplicate_confirm_asked", 0),
        "clarifications": ev.get("clarification_asked", 0),
    }


def impact_report() -> dict:
    """All-time impact. Assumption: each order saves MINUTES_SAVED_PER_ORDER minutes of typing, billing and
    follow-up; each automatic reminder saves MINUTES_SAVED_PER_REMINDER minutes."""
    with get_conn() as conn:
        orders = conn.execute("SELECT COUNT(*) FROM orders WHERE status IN ('confirmed','refunded')").fetchone()[0]
        avg_ms = conn.execute("SELECT AVG(processing_ms) FROM orders WHERE processing_ms IS NOT NULL").fetchone()[0]
        ev = dict(conn.execute("SELECT kind, COUNT(*) FROM events GROUP BY kind").fetchall())
        days = conn.execute("SELECT COUNT(DISTINCT date(created_at)) FROM orders").fetchone()[0] or 1
        per_day = conn.execute("""SELECT date(created_at) d, COUNT(*) n FROM orders WHERE status IN ('confirmed','refunded')
                                  GROUP BY d ORDER BY d""").fetchall()
    reminders = ev.get("reminder_sent", 0)
    minutes = orders * settings.minutes_saved_per_order + reminders * settings.minutes_saved_per_reminder
    return {
        "orders_handled": orders, "reminders_sent": reminders,
        "messages_handled": ev.get("parsed", 0),
        "duplicates_stopped": ev.get("duplicate_blocked", 0) + ev.get("duplicate_prevented", 0),
        "clarifications_asked": ev.get("clarification_asked", 0),
        "approvals_requested": ev.get("approval_requested", 0),
        "avg_seconds_per_order": round((avg_ms or 0) / 1000, 1),
        "minutes_saved": round(minutes, 1), "hours_saved": round(minutes / 60, 2),
        "hours_saved_per_day": round(minutes / 60 / days, 2),
        "assumption": f"{settings.minutes_saved_per_order:g} min per order (typing, GST bill, sending) + "
                      f"{settings.minutes_saved_per_reminder:g} min per payment reminder",
        "orders_per_day": [dict(r) for r in per_day],
    }


def daily_summary_text(day: date | None = None) -> str:
    s, r = summary(day), impact_report()
    low = ", ".join(f"{x['name']} ({x['stock']:g})" for x in s["low_stock"][:6]) or "sab theek"
    return (f"DukaanDost daily summary - {s['date']}\n"
            f"Orders: {s['orders']} (voice: {s['voice_orders']})\n"
            f"Revenue: Rs.{s['revenue']:.0f} (GST Rs.{s['gst_collected']:.0f})\n"
            f"Collected today: Rs.{s['collected_today']:.0f}\n"
            f"Pending payments: {s['pending_payments']} (Rs.{s['pending_amount']:.0f}), overdue: {s['overdue_payments']}\n"
            f"Reminders sent: {s['reminders_sent']} | Duplicates stopped: {s['duplicates_stopped']}\n"
            f"Pending approvals: {s['pending_approvals']}\n"
            f"Low stock: {low}\n"
            f"Time saved so far: {r['hours_saved']:.1f} hours ({r['orders_handled']} orders)")


def send_daily_summary(force: bool = False) -> bool:
    from .messaging import send_whatsapp
    if not settings.owner_whatsapp:
        return False
    d = now().date().isoformat()
    with get_conn() as conn:
        cur = conn.execute("INSERT OR IGNORE INTO summaries(date, sent_at) VALUES (?,?)", (d, ts()))
        if cur.rowcount == 0 and not force:
            return False  # already sent today
    send_whatsapp(settings.owner_whatsapp, daily_summary_text())
    log_event("summary_sent", settings.owner_whatsapp)
    return True
