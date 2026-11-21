
from fastapi import FastAPI

app = FastAPI(
    title="AI WhatsApp Shop Agent",
    description="AI-powered WhatsApp shop automation",
    version="1.0.0"
)

@app.get("/")
def home():
    return {
        "message": "AI WhatsApp Shop Agent is running!"
    }

@app.get("/health")
def health():
    return {
        "status": "healthy"
    }
