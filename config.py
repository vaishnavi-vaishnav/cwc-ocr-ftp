"""Central config for the FTP → S3 → OCR pipeline. All values via env (.env)."""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
STORAGE_DIR = Path(os.getenv("STORAGE_DIR", BASE_DIR / "storage"))

# Local working folders (the FTP drop zone + the sorted final-state folders).
# NOTE: OCR extracted data is console-logged only (not persisted) for now.
INCOMING_DIR = STORAGE_DIR / "incoming"     # FTP users drop PDFs here
PROCESSING_DIR = STORAGE_DIR / "processing"  # in-flight
DONE_DIR = STORAGE_DIR / "done"              # successfully processed (final)
FAILED_DIR = STORAGE_DIR / "failed"          # errored (final)

ALL_DIRS = [INCOMING_DIR, PROCESSING_DIR, DONE_DIR, FAILED_DIR]

# ---- FTP server ----
# Rooted at the whole storage tree so the SAME FTP account is used both to
# drop PDFs (into /incoming) and to retrieve final results (from /done, /results).
FTP_HOST = os.getenv("FTP_HOST", "0.0.0.0")
FTP_PORT = int(os.getenv("FTP_PORT", "2121"))
FTP_USER = os.getenv("FTP_USER", "cwcftp")
FTP_PASSWORD = os.getenv("FTP_PASSWORD", "cwcftp123")
FTP_ROOT = STORAGE_DIR
FTP_PASV_MIN = int(os.getenv("FTP_PASV_MIN", "30000"))
FTP_PASV_MAX = int(os.getenv("FTP_PASV_MAX", "30010"))

# (Object storage removed — everything lives on the local filesystem.)

# ---- OCR API (reuses BTS_Backend/app/ocr_api.py) ----
# The single extraction endpoint on the BTS backend (POST /extract). It is
# synchronous: one call returns fields, confidence, usage and cost.
OCR_BASE_URL = os.getenv("OCR_BASE_URL", "http://127.0.0.1:5001").rstrip("/")
OCR_API_URL = os.getenv("OCR_API_URL", f"{OCR_BASE_URL}/extract")
OCR_TIMEOUT = int(os.getenv("OCR_TIMEOUT", "180"))

# /extract is behind @require_auth. The scheduler is headless and has no user
# JWT, so it presents a shared secret instead — must match OCR_SERVICE_TOKEN in
# the backend's .env, where it is accepted only on the extraction endpoints.
OCR_SERVICE_TOKEN = os.getenv("OCR_SERVICE_TOKEN", "")

# ---- Processor ----
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "5"))      # seconds between scans (--watch)
STABILITY_SECONDS = int(os.getenv("STABILITY_SECONDS", "5"))  # file must be idle this long (avoids partial FTP uploads)
ALLOWED_EXTS = {".pdf", ".png", ".jpg", ".jpeg", ".webp"}

# ---- Request pacing (stay under the provider's rate limits) ----
# Gemini free tier is very restrictive (e.g. gemini-3.6-flash: 20 requests/DAY,
# and a few RPM). Paid tier is far higher. Set MAX_RPM to your tier's
# requests-per-minute and the processor spaces calls out accordingly, so the
# cooldown path is only a safety net rather than the normal case.
# Token use is NOT the binding constraint: one invoice averages ~2.9k tokens.
MAX_RPM = float(os.getenv("MAX_RPM", "10"))          # 0 = unlimited (no pacing)
MIN_REQUEST_GAP = (60.0 / MAX_RPM) if MAX_RPM > 0 else 0.0
MAX_PER_RUN = int(os.getenv("MAX_PER_RUN", "0"))      # 0 = no cap; e.g. 20 to respect a daily quota

# ---- Rate-limit handling (transient 429 / quota exhaustion) ----
# On a rate-limit the file is returned to incoming/ (NOT failed/) and the
# processor sleeps for a cooldown that backs off on repeated hits.
COOLDOWN_SECONDS = int(os.getenv("COOLDOWN_SECONDS", "60"))       # base cooldown
COOLDOWN_MAX_SECONDS = int(os.getenv("COOLDOWN_MAX_SECONDS", "900"))  # cap (15 min)
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "5"))  # give up -> failed/ after this many rate-limited attempts


def ensure_dirs():
    for d in ALL_DIRS:
        d.mkdir(parents=True, exist_ok=True)
