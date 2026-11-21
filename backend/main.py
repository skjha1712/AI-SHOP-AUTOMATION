from fastapi import FastAPI
from backend.config import settings

app = FastAPI(
    title=settings.APP_NAME,
    description="AI-powered WhatsApp shop automation",
    version="1.0.0",
)


@app.get("/")
def home():
    return {
        "message": f"{settings.APP_NAME} is running!",
        "environment": settings.APP_ENV,
    }


@app.get("/health")
def health():
    return {
        "status": "healthy",
        "environment": settings.APP_ENV,
    }
