import os
from dotenv import load_dotenv
from fastapi import FastAPI, Form, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from twilio.rest import Client

from backend.ai_agent import process_customer_message
from backend.config import settings
from database.db import (
    init_db,
    get_all_products,
    get_all_orders,
    update_order_status,
)

load_dotenv()

twilio_client = Client(
    os.getenv("TWILIO_ACCOUNT_SID"),
    os.getenv("TWILIO_AUTH_TOKEN"),
)

app = FastAPI(
    title="Dukaan Dost AI",
    description="AI-powered Hinglish WhatsApp shop automation",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

init_db()


class ChatRequest(BaseModel):
    message: str
    customer_name: str = "Ramesh Sharma"
    customer_phone: str = "whatsapp:+919876543210"


@app.get("/")
def home():
    return {"message": "Dukaan Dost AI is running!", "environment": settings.APP_ENV}


@app.get("/health")
def health():
    return {"status": "healthy", "environment": settings.APP_ENV}


@app.post("/api/chat")
def chat_with_ai(req: ChatRequest):
    return process_customer_message(
        message=req.message,
        customer_phone=req.customer_phone,
        customer_name=req.customer_name,
    )


@app.post("/webhook")
def whatsapp_webhook(Body: str = Form(default=""), From: str = Form(default="")):
    print(f"Incoming message from {From}: {Body}")
    result = process_customer_message(message=Body, customer_phone=From, customer_name=From)
    print(f"AI Reply: {result['reply']}")
    return Response(content="", status_code=200)


@app.get("/api/products")
def list_products():
    return {"products": get_all_products()}


@app.get("/api/orders")
def list_orders():
    return {"orders": get_all_orders()}


@app.post("/api/orders/{order_id}/accept")
def accept_order(order_id: int):
    result = update_order_status(order_id, "accepted")
    return result or {"error": "Order not found"}


@app.post("/api/orders/{order_id}/reject")
def reject_order(order_id: int):
    result = update_order_status(order_id, "rejected")
    return result or {"error": "Order not found"}