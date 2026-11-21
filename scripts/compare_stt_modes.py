"""Transcribe one voice note with each Saaras mode and show how the parser reads it.

    python scripts/compare_stt_modes.py path/to/voice.ogg
Pick the best mode and set STT_MODE in .env.
"""
import mimetypes
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend.db import init_db  # noqa: E402
from backend.parser import parse_message  # noqa: E402
from backend.seed import seed  # noqa: E402
from backend.voice import VoiceError, transcribe  # noqa: E402

path = Path(sys.argv[1])
ctype = mimetypes.guess_type(path.name)[0] or "audio/ogg"
init_db()
seed()
audio = path.read_bytes()
for mode in ("translate", "codemix", "translit", "transcribe"):
    try:
        text = transcribe(audio, ctype, mode=mode)
    except VoiceError as e:
        print(f"[{mode}] error: {e}")
        continue
    p = parse_message(text)
    print(f"[{mode}] {text}\n    -> {p.intent} {[(i['sku'], i['qty']) for i in p.items]} conf={p.confidence:.2f} "
          f"unknown={p.unknown}\n")
