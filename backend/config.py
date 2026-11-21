import os
from dotenv import load_dotenv

# Load environment variables from the .env file
load_dotenv()


class Settings:
    APP_NAME: str = os.getenv("APP_NAME", "AI WhatsApp Shop Agent")
    APP_ENV: str = os.getenv("APP_ENV", "development")
    PORT: int = int(os.getenv("PORT", 8001))


settings = Settings()