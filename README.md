# DukaanDost — AI WhatsApp Shop Agent (AI-SHOP-AUTOMATION)

A customer sends a Hinglish text or voice note on WhatsApp. The agent updates stock, sends a GST invoice PDF
and chases payment. It asks a human (the customer or the shop owner) only when unsure, and always before a
refund or discount.

```
Customer ─► Twilio WhatsApp ─► FastAPI /webhook (skips repeat MessageSid)
                                   │ voice note ─► Sarvam Saaras v4 (speech to text)
                                   ▼
                        LLM order parser (JSON + confidence; offline rule parser fallback)
                 unsure / refund / discount │           │ confident
                                  ▼                     ▼
                     Ask customer / owner YES-NO   Tools: check_stock · create_order · generate_invoice
                                                          send_whatsapp · schedule_reminder
                                   ▼
                     Streamlit dashboard (live stock, approvals, reports, chat simulator)
                     APScheduler: payment reminders (every minute) + daily owner summary
```

## Features

| Requirement | Where |
|---|---|
| Messy WhatsApp order becomes an inventory update | `backend/agent.py` → `tools.create_order` (atomic stock decrement) |
| GST invoice PDF sent back on WhatsApp | `backend/invoice.py` (GSTIN, HSN, CGST/SGST, amount in words) |
| Automatic payment reminder | `backend/scheduler.py` (+ UPI link, "paid" reply → owner confirms) |
| Hinglish text + voice notes | `backend/parser.py` (LLM + rule fallback), `backend/voice.py` (Sarvam) |
| Never processes the same order twice | MessageSid dedup + "Same order again?" check within 10 minutes |
| Owner approves refunds and price changes | `approvals` queue, owner replies `YES 3` / `NO 3`, or uses the dashboard |
| Daily summary to owner | 21:00 daily (configurable), or the owner sends `summary` |
| Hours-saved report | Dashboard → Reports, `GET /api/report` |
| Bonus: Hindi voice reply, backup chat simulator | `TTS_ENABLED=true`, Dashboard → Chat simulator |

## Run it

Requires Python 3.11+ (the pinned packages don't install on 3.10).

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env            # then fill in your keys
python scripts/show_products.py # seeds 30 kirana products, prints stock

# terminal 1: API + webhook + scheduler
uvicorn backend.main:app --port 8000
# terminal 2: owner dashboard
streamlit run dashboard/app.py
# terminal 3: public URL for Twilio
ngrok http 8000
```

With no keys at all, the app still runs end to end: replies are only logged, and the dashboard's Chat
simulator drives the same pipeline with the offline rule parser. Voice notes need `SARVAM_API_KEY`.

### Connect WhatsApp (Twilio sandbox)
1. Twilio Console → Messaging → Try it out → Send a WhatsApp message. From **both** the customer phone and
   the owner phone, send `join <your-code>` to +1 415 523 8886.
2. Under Sandbox settings, set "When a message comes in" to `https://<ngrok-id>.ngrok-free.app/webhook` (POST).
3. Put the same base URL in `PUBLIC_BASE_URL`. Twilio downloads invoice PDFs from it, and webhook signatures
   are checked against it. Restart uvicorn after changing `.env`.
4. Send "hi". The bot should reply.

The sandbox session expires after 24 hours of inactivity, so re-send the join code on demo morning.

### Owner WhatsApp commands
`YES 3` / `NO 3` (approve or reject request A3) · `YES 4 10` (approve a 10% discount) · `PAID 12` (confirm payment) · `summary`

## Tests and accuracy

```bash
pytest -q                               # 16 end-to-end tests (offline)
python scripts/eval_parser.py           # accuracy on 30 messy Hinglish messages (configured LLM)
python scripts/eval_parser.py --rules   # same with the offline rule parser
python scripts/compare_stt_modes.py voice.ogg   # pick the best Saaras mode for STT_MODE
```

## Demo tips
- `DEMO_PAYMENT_DUE_MINUTES=2` makes every payment fall due 2 minutes after the order, so the reminder
  arrives during the demo. Set it to `0` for real terms ("kal" = tomorrow).
- Hours saved = orders × `MINUTES_SAVED_PER_ORDER` (5) + reminders × `MINUTES_SAVED_PER_REMINDER` (2).
- GST rates in `backend/seed.py` follow the Sept-2025 GST 2.0 slabs as best known. Verify them with a CA
  before billing for real.
- Data (SQLite DB, invoices) lives in `data/`, which is git-ignored. Run `python scripts/show_products.py --reset`
  to wipe it and start fresh.
