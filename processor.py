"""
Processor: watches the local FTP drop folder, runs OCR, sorts files locally.

Flow per file:
  storage/incoming/<f>  --(stable?)-->  storage/processing/<f>
    -> POST to the BTS_Backend OCR API (reuses build/extraction.py, Gemini)
    -> emit a structured log (fields + tokens + INR cost) to Mock-Logging / CloudWatch
    -> success: move to storage/done/<f>   |   failure: move to storage/failed/<f>

No object storage — everything stays on the local filesystem. Logs go to the
centralized ingest endpoint (see cwc_logging.py), not the console.

Run modes:
  python processor.py            # continuous watch loop (poll every POLL_INTERVAL s)
  python processor.py --watch    # same as above
  python processor.py --once     # single pass then exit (use from cron)
"""
import sys
import time
import uuid
import shutil
from datetime import datetime, timezone

import requests

import config
from cwc_logging import get_logger

log = get_logger("ftp-ocr-processor")
SOURCE = "ftp"  # everything this processor picks up arrived via FTP


def _is_stable(path) -> bool:
    """True if the file hasn't been modified for STABILITY_SECONDS (avoids
    grabbing a PDF that's still mid-upload over FTP)."""
    try:
        age = time.time() - path.stat().st_mtime
        return age >= config.STABILITY_SECONDS
    except FileNotFoundError:
        return False


def _candidates():
    if not config.INCOMING_DIR.exists():
        return []
    out = []
    for p in sorted(config.INCOMING_DIR.iterdir()):
        if p.is_file() and p.suffix.lower() in config.ALLOWED_EXTS and _is_stable(p):
            out.append(p)
    return out


def _unique_dest(dest_dir, name):
    dest = dest_dir / name
    if not dest.exists():
        return dest
    stem, suf = dest.stem, dest.suffix
    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return dest_dir / f"{stem}__{ts}{suf}"


def _log_extraction(flog, filename, data):
    """Log the extracted fields for this file.

    Token usage and cost are NOT in this payload — the extraction endpoints return
    only what the web app consumes (fields/confidence). The backend emits its own
    'OCR extract completed' line carrying model/tokens/cost under the SAME
    trace_id, so the admin panel still assembles one complete task."""
    conf = data.get("confidence", {})
    flog.info("OCR extracted", context={
        "file": filename,
        "source": SOURCE,
        "invoice_id": data.get("invoice_id"),
        "fields": data.get("fields"),
        "reconciled": conf.get("reconciled"),
    })


class RateLimited(Exception):
    """Transient: provider quota/rate limit. The file goes back to incoming/."""


def _is_rate_limited(status_code, message) -> bool:
    m = (message or "").lower()
    return status_code == 429 or "429" in m or "quota" in m or "rate limit" in m or "resource_exhausted" in m


def _auth_headers() -> dict:
    """Machine auth for the extraction endpoints (they otherwise need a user JWT)."""
    h = {}
    if config.OCR_SERVICE_TOKEN:
        h["X-Service-Token"] = config.OCR_SERVICE_TOKEN
    return h


def _json_or_error(resp):
    try:
        return resp.json()
    except ValueError:
        return {"success": False, "message": f"OCR HTTP {resp.status_code} (non-JSON response)"}


def _call_ocr(path, trace_id):
    """Drive the backend's async extraction: upload -> poll status -> fetch result.
    Returns the result payload ({fields, confidence, ...})."""
    _pace()  # keep under MAX_RPM

    # 1. upload
    with open(path, "rb") as fh:
        resp = requests.post(
            config.OCR_UPLOAD_URL,
            files={"file": (path.name, fh, "application/pdf")},
            data={"trace_id": trace_id, "source": SOURCE},
            headers=_auth_headers(),
            timeout=config.OCR_TIMEOUT,
        )
    data = _json_or_error(resp)
    if resp.status_code not in (200, 202) or not data.get("success"):
        msg = data.get("message") or f"OCR upload HTTP {resp.status_code}"
        if _is_rate_limited(resp.status_code, msg):
            raise RateLimited(msg)
        raise RuntimeError(msg)

    invoice_id = data.get("invoice_id")
    if not invoice_id:
        raise RuntimeError("OCR upload returned no invoice_id")

    # 2. poll until the background job finishes
    deadline = time.time() + config.OCR_POLL_TIMEOUT
    while True:
        if time.time() > deadline:
            raise RuntimeError(f"OCR extraction timed out after {config.OCR_POLL_TIMEOUT}s")
        time.sleep(config.OCR_POLL_INTERVAL)
        s = requests.get(f"{config.OCR_STATUS_URL}/{invoice_id}",
                         headers=_auth_headers(), timeout=config.OCR_TIMEOUT)
        sdata = _json_or_error(s)
        if s.status_code != 200 or not sdata.get("success"):
            raise RuntimeError(sdata.get("message") or f"OCR status HTTP {s.status_code}")
        status = sdata.get("status")
        if status == "extracted":
            break
        if status == "failed":
            msg = sdata.get("error") or "extraction failed"
            # Provider rate limits surface as the job error — treat as transient.
            if _is_rate_limited(200, msg):
                raise RateLimited(msg)
            raise RuntimeError(msg)

    # 3. fetch the extracted fields
    r = requests.get(f"{config.OCR_RESULT_URL}/{invoice_id}",
                     headers=_auth_headers(), timeout=config.OCR_TIMEOUT)
    rdata = _json_or_error(r)
    if r.status_code != 200 or not rdata.get("success"):
        raise RuntimeError(rdata.get("message") or f"OCR result HTTP {r.status_code}")
    return rdata


# filename -> how many times it has been rate-limited (drives backoff + give-up)
_retries: dict = {}


def _cooldown_for(attempt: int) -> int:
    """Exponential backoff, capped."""
    return min(config.COOLDOWN_SECONDS * (2 ** max(0, attempt - 1)), config.COOLDOWN_MAX_SECONDS)


_last_request_at = 0.0


def _pace():
    """Space requests out to stay under MAX_RPM, so we don't trip a 429 at all."""
    global _last_request_at
    gap = config.MIN_REQUEST_GAP
    if gap <= 0:
        return
    wait = gap - (time.time() - _last_request_at)
    if wait > 0:
        time.sleep(wait)
    _last_request_at = time.time()


def process_one(src):
    """Returns "done" | "failed" | "rate_limited" (file returned to incoming/)."""
    name = src.name
    trace_id = uuid.uuid4().hex
    flog = get_logger("ftp-ocr-processor").bind(trace_id=trace_id, source=SOURCE)
    proc = _unique_dest(config.PROCESSING_DIR, name)
    shutil.move(str(src), str(proc))
    flog.info("Processing file", context={"file": name, "source": SOURCE})
    try:
        data = _call_ocr(proc, trace_id)
        _log_extraction(flog, name, data)
        dest = _unique_dest(config.DONE_DIR, name)
        shutil.move(str(proc), str(dest))
        _retries.pop(name, None)
        flog.info("File done", context={"file": name, "source": SOURCE, "dest": str(dest.relative_to(config.STORAGE_DIR))})
        return "done"

    except RateLimited as e:
        attempt = _retries.get(name, 0) + 1
        _retries[name] = attempt
        if attempt > config.MAX_RETRIES:
            dest = _unique_dest(config.FAILED_DIR, name)
            shutil.move(str(proc), str(dest))
            _retries.pop(name, None)
            flog.error("File failed after retries", error=e, context={
                "file": name, "source": SOURCE, "attempts": attempt,
                "reason": "rate_limited", "dest": str(dest.relative_to(config.STORAGE_DIR)),
            })
            return "failed"
        # transient: put it BACK in incoming/ so it is retried after the cooldown
        back = _unique_dest(config.INCOMING_DIR, name)
        shutil.move(str(proc), str(back))
        flog.warn("Rate limited — requeued", context={
            "file": name, "source": SOURCE, "attempt": attempt,
            "max_retries": config.MAX_RETRIES, "cooldown_s": _cooldown_for(attempt),
            "detail": str(e)[:200],
        })
        return "rate_limited"

    except Exception as e:
        dest = _unique_dest(config.FAILED_DIR, name)
        shutil.move(str(proc), str(dest))
        _retries.pop(name, None)
        flog.error("File failed", error=e, context={"file": name, "source": SOURCE, "dest": str(dest.relative_to(config.STORAGE_DIR))})
        return "failed"


def run_once() -> tuple:
    """Returns (processed_count, cooldown_seconds). A non-zero cooldown means we
    hit a provider rate limit and should pause before the next scan."""
    config.ensure_dirs()
    files = _candidates()
    if not files:
        return 0, 0
    if config.MAX_PER_RUN > 0 and len(files) > config.MAX_PER_RUN:
        log.info("Capping batch to MAX_PER_RUN", context={"found": len(files), "cap": config.MAX_PER_RUN})
        files = files[: config.MAX_PER_RUN]
    log.info("Scan found files", context={"count": len(files)})
    n = 0
    for f in files:
        result = process_one(f)
        n += 1
        if result == "rate_limited":
            # Stop this batch immediately — the whole provider is throttled, so
            # trying the next file would just burn another 429.
            attempt = _retries.get(f.name, 1)
            cd = _cooldown_for(attempt)
            log.warn("Cooling down after rate limit", context={"cooldown_s": cd, "remaining_files": len(files) - n})
            return n, cd
    return n, 0


def run_watch():
    config.ensure_dirs()
    log.info("Processor watching", context={
        "incoming": str(config.INCOMING_DIR),
        "poll_interval_s": config.POLL_INTERVAL,
        "ocr_url": config.OCR_API_URL,
        "cooldown_s": config.COOLDOWN_SECONDS,
        "max_retries": config.MAX_RETRIES,
    })
    while True:
        cooldown = 0
        try:
            _, cooldown = run_once()
        except Exception as e:
            log.error("Scan error", error=e)
        time.sleep(cooldown if cooldown else config.POLL_INTERVAL)


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "--watch"
    if mode == "--once":
        n, cd = run_once()
        log.info("Processed batch", context={"count": n, "cooldown_s": cd})
    else:
        run_watch()
