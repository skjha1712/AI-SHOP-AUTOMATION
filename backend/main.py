"""DukaanDost FastAPI app: Twilio WhatsApp webhook + small JSON API for the dashboard."""
import logging
import uuid
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from twilio.request_validator import RequestValidator

from . import agent, scheduler, tools
from .config import settings
from .db import get_conn, init_db, mark_processed
from .reports import daily_summary_text, impact_report, send_daily_summary, summary
from .seed import seed

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("dukaandost")
EMPTY_TWIML = '<?xml version="1.0" encoding="UTF-8"?><Response></Response>'


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    seed()  # inserts the demo catalog only if products are missing
    scheduler.start()
    if not settings.twilio_enabled:
        log.warning("Twilio not configured: replies are only logged (dashboard simulator still works).")
    if settings.llm is None:
        log.warning("No LLM configured: using the offline rule-based Hinglish parser.")
    yield
    scheduler.stop()


app = FastAPI(title="DukaanDost - AI WhatsApp Shop Agent",
              description="AI-powered WhatsApp shop automation", version="1.0.0", lifespan=lifespan)
settings.data_dir.mkdir(parents=True, exist_ok=True)
(settings.invoice_dir).mkdir(parents=True, exist_ok=True)
(settings.media_dir).mkdir(parents=True, exist_ok=True)
# Only the invoices and media folders are public (Twilio fetches attachments from here).
app.mount("/files/invoices", StaticFiles(directory=settings.invoice_dir), name="invoices")
app.mount("/files/media", StaticFiles(directory=settings.media_dir), name="media")


@app.get("/")
def home():
    return {"message": "AI WhatsApp Shop Agent is running!", "agent": "DukaanDost"}


@app.get("/health")
def health():
    return {"status": "healthy", "twilio": settings.twilio_enabled, "llm": settings.llm_provider if settings.llm else "rules",
            "voice": bool(settings.sarvam_api_key), "owner": bool(settings.owner_whatsapp)}


@app.post("/webhook")
async def whatsapp_webhook(request: Request, background: BackgroundTasks):
    form = await request.form()
    params = {k: str(v) for k, v in form.items()}
    if settings.validate_twilio_signature and settings.twilio_auth_token:
        url = f"{settings.public_base_url}/webhook" if settings.public_base_url else str(request.url)
        if not RequestValidator(settings.twilio_auth_token).validate(url, params, request.headers.get("X-Twilio-Signature", "")):
            log.warning("Rejected webhook: bad Twilio signature (check PUBLIC_BASE_URL matches the ngrok URL)")
            raise HTTPException(status_code=403, detail="Invalid Twilio signature")
    sid = params.get("MessageSid") or params.get("SmsMessageSid")
    phone = params.get("From", "")
    if not sid or not phone:
        raise HTTPException(status_code=400, detail="Missing MessageSid/From")
    # Duplicate check happens before we acknowledge, so Twilio retries never create a second order.
    if not mark_processed(sid, phone):
        from .db import log_event
        log_event("duplicate_blocked", phone, {"sid": sid})
        return Response(EMPTY_TWIML, media_type="application/xml")
    media_url = params.get("MediaUrl0") if int(params.get("NumMedia", "0") or 0) > 0 else None
    background.add_task(agent.process_message, phone, params.get("Body", ""), sid, media_url,
                        params.get("MediaContentType0"), params.get("ProfileName"))
    return Response(EMPTY_TWIML, media_type="application/xml")


# --------------------------------------------------------------------------- dashboard API

class SimMessage(BaseModel):
    phone: str = "sim:+919999900001"
    text: str
    sid: str | None = None
    name: str | None = "Demo Customer"


def _new_messages(phone: str, after_id: int) -> list[dict]:
    with get_conn() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT * FROM messages WHERE id>? AND direction='out' ORDER BY id", (after_id,))]


def _last_message_id() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COALESCE(MAX(id),0) FROM messages").fetchone()[0]


@app.post("/api/simulate")
def simulate(msg: SimMessage):
    """Backup chat: runs the exact same pipeline as WhatsApp, synchronously."""
    last = _last_message_id()
    processed = agent.receive(msg.phone, msg.text, msg.sid or f"SIM{uuid.uuid4().hex}", profile_name=msg.name)
    return {"processed": processed, "replies": _new_messages(msg.phone, last)}


@app.post("/api/simulate/voice")
async def simulate_voice(file: UploadFile = File(...), phone: str = Form("sim:+919999900001"),
                         name: str = Form("Demo Customer")):
    last = _last_message_id()
    audio = await file.read()
    sid = f"SIM{uuid.uuid4().hex}"
    mark_processed(sid, phone)
    agent.process_message(phone, "", sid, None, file.content_type or "audio/ogg", name, audio_bytes=audio)
    return {"processed": True, "replies": _new_messages(phone, last)}


class Decision(BaseModel):
    approve: bool
    percent: float | None = None


@app.get("/api/approvals")
def list_approvals(status: str = "pending"):
    with get_conn() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM approvals WHERE status=? ORDER BY id DESC", (status,))]


@app.post("/api/approvals/{approval_id}/decide")
def decide(approval_id: int, d: Decision):
    result = agent.decide_approval(approval_id, d.approve, d.percent, by="dashboard")
    tools.notify_owner(f"(Dashboard) {result}")
    return {"result": result}


@app.post("/api/orders/{order_id}/mark-paid")
def mark_paid(order_id: int):
    o = tools.mark_paid(order_id, by="dashboard")
    if not o:
        raise HTTPException(404, "No unpaid payment for this order")
    from .messaging import send_whatsapp
    send_whatsapp(o["phone"], f"Order #{o['id']} ka payment Rs.{o['amount_due']:.0f} mil gaya. Dhanyavaad!")
    return {"ok": True}


class PriceChange(BaseModel):
    price: float | None = None
    stock: float | None = None


@app.post("/api/products/{sku}")
def update_product(sku: str, change: PriceChange):
    """Owner-only edits from the dashboard (price changes never come from customer chats)."""
    from .config import ts
    with get_conn() as conn:
        if change.price is not None:
            if change.price <= 0:
                raise HTTPException(400, "Price must be positive")
            conn.execute("UPDATE products SET price=?, updated_at=? WHERE sku=?", (change.price, ts(), sku))
        if change.stock is not None:
            conn.execute("UPDATE products SET stock=?, updated_at=? WHERE sku=?", (max(0, change.stock), ts(), sku))
    return {"ok": True}


@app.post("/api/jobs/reminders")
def run_reminders():
    return {"sent": scheduler.send_due_reminders()}


@app.get("/api/summary")
def get_summary():
    return {"summary": summary(), "text": daily_summary_text()}


@app.post("/api/summary/send")
def post_summary():
    return {"sent": send_daily_summary(force=True), "text": daily_summary_text()}


@app.get("/api/report")
def get_report():
    return impact_report()
