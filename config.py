"""Central config for the FTP -> OCR pipeline.

Deployment-specific values (hosts, ports, credentials, secrets) stay in .env.
Tuning knobs that were settled during testing — pacing, retry/cooldown,
timeouts — are hardcoded constants below instead: they don't vary per
deployment, and a stray .env value silently overriding a tuned default was a
recurring source of confusion. Change them here if they ever need to move.
"""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
STORAGE_DIR = Path(os.getenv("STORAGE_DIR", BASE_DIR / "storage"))

# Local working folders (the FTP drop zone + the sorted final-state folders).
INCOMING_DIR = STORAGE_DIR / "incoming"     # FTP users drop PDFs here
PROCESSING_DIR = STORAGE_DIR / "processing"  # in-flight
DONE_DIR = STORAGE_DIR / "done"              # successfully processed (final)
FAILED_DIR = STORAGE_DIR / "failed"          # errored (final)
DUPLICATE_DIR = STORAGE_DIR / "duplicate"    # duplicate invoices (final)

# Per-task JSON records (status + extracted fields/confidence once done) —
# see data_store.py. This pipeline is the single source of truth for them:
# BTS_Backend and the admin panel both read these files over FTP rather than
# keeping copies, so this lives INSIDE the FTP root deliberately. Not
# separately configurable for that reason — pointing it outside STORAGE_DIR
# would make it unreachable and silently break both consumers.
DATA_DIR = STORAGE_DIR / "data"
TASKS_DIR = DATA_DIR / "tasks"
# Untouched /extract (OCR) responses, one per task — raw/<task_id>.json.
RAW_DIR = DATA_DIR / "raw"

# Markers written by BTS_Backend (over FTP, write-scoped account) once an
# employee has actually submitted an invoice built from a task, so it drops
# out of the inbox. Owned by this pipeline so the state survives a backend
# redeploy.
CONSUMED_DIR = STORAGE_DIR / "consumed"

ALL_DIRS = [INCOMING_DIR, PROCESSING_DIR, DONE_DIR, FAILED_DIR, DUPLICATE_DIR, CONSUMED_DIR]

# ---- FTP server ----
# Rooted at the whole storage tree so the SAME FTP account is used both to
# drop PDFs (into /incoming) and to retrieve final results (from /done, /results).
FTP_HOST = os.getenv("FTP_HOST", "0.0.0.0")
FTP_PORT = int(os.getenv("FTP_PORT", "2121"))
FTP_USER = os.getenv("FTP_USER", "cwcftp")
FTP_PASSWORD = os.getenv("FTP_PASSWORD", "cwcftp123")
FTP_ROOT = STORAGE_DIR

# Second, READ-ONLY account for service consumers (BTS_Backend and the admin
# panel read task records and original PDFs over FTP). Deliberately not the
# upload account above: this one can list and download but not write, rename
# or delete, so a compromised consumer can't destroy invoices.
# Left unset = the account simply isn't created.
FTP_READ_USER = os.getenv("FTP_READ_USER", "cwcread")
FTP_READ_PASSWORD = os.getenv("FTP_READ_PASSWORD", "")

# Third account, write-scoped to CONSUMED_DIR only, used by BTS_Backend to mark
# a task as submitted. Rooted at that one folder and cannot delete or rename,
# so the worst this credential can do is leave junk in consumed/ — it can't
# reach an invoice.
FTP_MARK_USER = os.getenv("FTP_MARK_USER", "cwcmark")
FTP_MARK_PASSWORD = os.getenv("FTP_MARK_PASSWORD", "")
FTP_PASV_MIN = int(os.getenv("FTP_PASV_MIN", "30000"))
FTP_PASV_MAX = int(os.getenv("FTP_PASV_MAX", "30010"))

# (Object storage removed — everything lives on the local filesystem.)

# ---- OCR API (BTS_Backend's /extract — app/ocr_api.py locally, or the main
# backend app/build/views.py in production) ----
# Base URL of the backend process; the request path is a fixed constant below,
# never env-overridable, so the two can't drift apart or be misconfigured.
FTP_BACKEND_API_URL = os.getenv("FTP_BACKEND_API_URL", "http://127.0.0.1:5001").rstrip("/")
OCR_EXTRACT_PATH = "/extract"
OCR_API_URL = f"{FTP_BACKEND_API_URL}{OCR_EXTRACT_PATH}"  # constructed, not read from env

# /extract is behind @require_user_or_service_auth. The scheduler is headless and
# has no user JWT, so it presents a shared secret instead — must match
# OCR_SERVICE_TOKEN in the backend's .env, where it is accepted only on the
# extraction endpoints.
OCR_SERVICE_TOKEN = os.getenv("OCR_SERVICE_TOKEN", "")

# ---- Processor tuning (read from .env) ----
OCR_TIMEOUT = int(os.getenv("OCR_TIMEOUT", "180"))             # seconds to wait for one /extract call
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "5"))             # seconds between incoming/ scans (--watch)
STABILITY_SECONDS = int(os.getenv("STABILITY_SECONDS", "5"))         # file must be idle this long before pickup (avoids partial FTP uploads)

# Allowed file extensions (read from .env, comma-separated)
_allowed_exts_str = os.getenv("ALLOWED_FILE_EXTENSIONS", "pdf")
ALLOWED_EXTS = {f'.{ext.strip()}' for ext in _allowed_exts_str.split(',')}

# ---- Request pacing (read from .env) ----
# MAX_RPM assumes a paid tier; the processor spaces calls out accordingly so the
# cooldown path below is a safety net rather than the normal case. Token use is
# NOT the binding constraint: one invoice averages ~2.9k tokens.
MAX_RPM = int(os.getenv("MAX_RPM", "1000"))                # 0 would mean unlimited (no pacing)
MIN_REQUEST_GAP = (60.0 / MAX_RPM) if MAX_RPM > 0 else 0.0
MAX_PER_RUN = int(os.getenv("MAX_PER_RUN", "0"))                # 0 = no cap per scan; set > 0 to respect a daily quota

# ---- Rate-limit handling (read from .env) ----
# On a rate-limit the file is returned to incoming/ (NOT failed/) and the
# processor sleeps for a cooldown that backs off on repeated hits.
COOLDOWN_SECONDS = int(os.getenv("COOLDOWN_SECONDS", "60"))          # base cooldown
COOLDOWN_MAX_SECONDS = int(os.getenv("COOLDOWN_MAX_SECONDS", "900"))     # cap (15 min)
MAX_RETRIES = int(os.getenv("MAX_RETRIES", "5"))                # give up -> failed/ after this many rate-limited attempts


# ---- Database Configuration (CWCBTS - same as BTS_Backend) ----
DB_HOST = os.getenv("DB_HOST", "10.1.0.34")
DB_PORT = int(os.getenv("DB_PORT", "1433"))
DB_NAME = os.getenv("DB_NAME", "CWCBTS")
DB_USER = os.getenv("DB_USER", "cwconborddev")
DB_PASSWORD = os.getenv("DB_PASSWORD", "Cwcadmin@321")
DB_DRIVER = os.getenv("DB_DRIVER", "ODBC Driver 18 for SQL Server")

# Build connection string
DB_CONNECTION_STRING = (
    f"DRIVER={DB_DRIVER};"
    f"SERVER={DB_HOST};"
    f"DATABASE={DB_NAME};"
    f"UID={DB_USER};"
    f"PWD={DB_PASSWORD};"
    f"TrustServerCertificate=yes;"
)

# ---- SAP OData Configuration ----
SAP_BASE_URL = os.getenv("SAP_BASE_URL", "https://portal.erpcwc.com")
SAP_USER = os.getenv("SAP_USER", "DS4_BTP")
SAP_PASSWORD = os.getenv("SAP_PASSWORD", "Password920@ds4")
SAP_CLIENT_ID = os.getenv("SAP_CLIENT_ID", "120")
SAP_TIMEOUT = int(os.getenv("SAP_TIMEOUT", "30"))
SAP_RETRIES = int(os.getenv("SAP_RETRIES", "3"))

# ---- AWS S3 Configuration ----
AWS_S3_BUCKET = os.getenv("AWS_S3_BUCKET", "cwcerp-accenture-dev-bucket")
AWS_S3_REGION = os.getenv("AWS_S3_BUCKET_REGION", "ap-south-1")
AWS_ACCESS_KEY = os.getenv("AWS_ACCESS_KEY", "")
AWS_SECRET_KEY = os.getenv("AWS_ACCESS_SECRET_KEY", "")

# ---- Email Configuration ----
SMTP_SERVER = os.getenv("SMTP_SERVER", "smtp.sendgrid.net")
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_USERNAME = os.getenv("SMTP_USERNAME", "apikey")
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SENDER_EMAIL = os.getenv("SENDER_EMAIL", "notifications@erpcwc.com")


def ensure_dirs():
    for d in ALL_DIRS:
        d.mkdir(parents=True, exist_ok=True)
    TASKS_DIR.mkdir(parents=True, exist_ok=True)
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    DATA_DIR.mkdir(parents=True, exist_ok=True)
