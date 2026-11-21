
from fastapi import FastAPI

app = FastAPI(
    title="AI Shop Automation",
    description="AI-powered WhatsApp Shop Assistant",
    version="1.0.0"
)


@app.get("/")
def home():
    return {
        "status": "success",
        "message": "AI Shop Automation is running!"
    }


@app.get("/health")
def health_check():
    return {
        "status": "healthy"
    }
