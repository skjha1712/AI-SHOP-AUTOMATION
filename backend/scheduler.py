"""Background jobs: payment reminders (every minute) and the daily owner summary."""
import logging
from datetime import timedelta

from apscheduler.schedulers.background import BackgroundScheduler

from . import tools
from .config import now, settings, ts
from .db import get_conn, log_event
from .messaging import send_whatsapp
from .reports import send_daily_summary

log = logging.getLogger(__name__)
_scheduler: BackgroundScheduler | None = None


def send_due_reminders() -> int:
    """Find unpaid orders past their due time and send a polite Hinglish reminder."""
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT p.order_id FROM payments p JOIN orders o ON o.id=p.order_id
               WHERE p.status='unpaid' AND o.status='confirmed' AND p.due_at<=? AND p.reminders_sent<?
                     AND (p.next_reminder_at IS NULL OR p.next_reminder_at<=?)""",
            (ts(), settings.max_reminders, ts())).fetchall()
    sent = 0
    for r in rows:
        order = tools.get_order(r["order_id"])
        # claim the reminder first so a slow send can't cause a double reminder
        with get_conn() as conn:
            cur = conn.execute(
                """UPDATE payments SET reminders_sent=reminders_sent+1, last_reminder_at=?, next_reminder_at=?
                   WHERE order_id=? AND status='unpaid' AND reminders_sent<?""",
                (ts(), ts(now() + timedelta(minutes=settings.reminder_repeat_minutes)), order["id"], settings.max_reminders))
            if cur.rowcount != 1:
                continue
        name = order.get("customer_name") or "ji"
        msg = (f"Namaste {name}! {settings.shop_name} se yaad dila rahe hain: order #{order['id']} "
               f"(invoice {order['invoice_no']}) ka Rs.{order['amount_due']:.0f} baaki hai.\n"
               "Jab suvidha ho tab payment kar dijiye.")
        upi = tools.upi_link(order["amount_due"], order)
        if upi:
            msg += f"\nUPI: {upi}"
        msg += "\nPayment ho gaya ho to \"paid\" likh dijiye. Dhanyavaad!"
        send_whatsapp(order["phone"], msg)
        log_event("reminder_sent", order["phone"], {"order_id": order["id"]})
        sent += 1
    return sent


def _safe(fn):
    def run():
        try:
            fn()
        except Exception:
            log.exception("Scheduled job %s failed", fn.__name__)
    run.__name__ = fn.__name__
    return run


def start() -> None:
    global _scheduler
    if _scheduler or not settings.scheduler_enabled:
        return
    hh, mm = (int(x) for x in settings.daily_summary_time.split(":"))
    _scheduler = BackgroundScheduler(timezone=settings.timezone)
    _scheduler.add_job(_safe(send_due_reminders), "interval", seconds=settings.reminder_check_seconds,
                       id="reminders", max_instances=1, coalesce=True)
    _scheduler.add_job(_safe(send_daily_summary), "cron", hour=hh, minute=mm, id="daily_summary",
                       max_instances=1, coalesce=True, misfire_grace_time=3600)
    _scheduler.start()
    log.info("Scheduler started: reminders every %ss, summary at %s", settings.reminder_check_seconds,
             settings.daily_summary_time)


def stop() -> None:
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None
