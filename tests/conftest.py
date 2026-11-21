import os
import sys
from pathlib import Path

# Isolate tests from any real credentials in .env (load_dotenv never overrides existing vars).
for k, v in {"TWILIO_ACCOUNT_SID": "", "TWILIO_AUTH_TOKEN": "", "SARVAM_API_KEY": "", "LLM_PROVIDER": "none",
             "LLM_API_KEY": "", "OWNER_WHATSAPP": "sim:owner", "SCHEDULER_ENABLED": "false",
             "PUBLIC_BASE_URL": "", "DEMO_PAYMENT_DUE_MINUTES": "2", "SHOP_UPI_ID": "sharmakirana@upi",
             "VALIDATE_TWILIO_SIGNATURE": "false", "TTS_ENABLED": "false"}.items():
    os.environ[k] = v
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pytest  # noqa: E402

from backend.config import settings  # noqa: E402


@pytest.fixture(autouse=True)
def fresh_db(tmp_path):
    settings.data_dir = tmp_path
    from backend.seed import seed
    seed(reset=True)
    yield
