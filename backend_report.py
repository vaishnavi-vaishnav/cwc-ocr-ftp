"""Push FTP-inbox lifecycle events to BTS_Backend (POST /ftp-invoices/report),
for the employee FTP-inbox UI.

This pipeline may run on a different machine than BTS_Backend, with no way
for BTS_Backend to reach back in — no public IP, no port-forwarding on
whoever's box this is. So state flows OUTBOUND only, the same direction the
existing /extract call already uses (and already proves works through
firewalls/NAT): the pipeline pushes, BTS_Backend keeps its own local copy.
data_store.py's local records stay too — this pipeline's own copy, useful on
its own, kept independently of whatever BTS_Backend does with its copy.

Best-effort: a failed report is logged and dropped, never raised. Reporting
must never block file processing.
"""
import requests

import config
from cwc_logging import get_logger

log = get_logger("ftp-ocr-processor")

REPORT_URL = f"{config.FTP_BACKEND_API_URL}/ftp-invoices/report"
REPORT_TIMEOUT = 10  # seconds — short, so an unreachable backend can't stall processing


def _auth_headers() -> dict:
    # Same shared secret /extract already uses (require_user_or_service_auth
    # on the backend accepts it on both routes) — no new credential needed.
    return {"X-Service-Token": config.OCR_SERVICE_TOKEN} if config.OCR_SERVICE_TOKEN else {}


def report(task_id: str, filename: str, status: str, **extra) -> None:
    try:
        resp = requests.post(
            REPORT_URL,
            json={"task_id": task_id, "filename": filename, "status": status, **extra},
            headers=_auth_headers(),
            timeout=REPORT_TIMEOUT,
        )
        if resp.status_code != 200:
            log.warn("FTP-inbox report rejected", context={
                "task_id": task_id, "status": status, "http_status": resp.status_code,
            })
    except Exception as e:
        log.warn("FTP-inbox report failed (best-effort, dropped)", context={
            "task_id": task_id, "status": status, "error": str(e),
        })
