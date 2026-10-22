"""
Processor: watches the local FTP drop folder, runs OCR, sorts files locally.

Flow per file:
  storage/incoming/<f>  --(stable?)-->  storage/processing/<f>
    -> POST to the BTS_Backend OCR API (reuses build/extraction.py)
    -> write the result to storage/data/tasks/<task_id>.json (see data_store.py)
    -> success: move to storage/done/<f>   |   failure: move to storage/failed/<f>

This pipeline is the single source of truth. It pushes nothing: BTS_Backend and
the admin panel both READ storage/data/ and the PDFs back over this repo's own
FTP server, so neither keeps a copy. Everything stays on the local filesystem —
no object storage.

Scheduling lives HERE, in this process — a fixed POLL_INTERVAL cadence driven
by run_watch(). Nothing external drives it: no OS cron, no EventBridge/Lambda,
no external trigger of any kind. Run it as a long-lived service
(systemd/launchd, a container, or just a terminal) and it schedules itself.

Run modes:
  python processor.py            # continuous watch loop (scans every POLL_INTERVAL s)
  python processor.py --watch    # same as above
  python processor.py --once     # single pass then exit (manual / debugging)
"""
import signal
import sys
import threading
import time
import uuid
import shutil
from datetime import datetime, timezone
import logging

import requests

import config
import data_store
from cwc_logging import get_logger

# Initialize BTS Creation Service; if dependencies fail, we'll skip it
bts_service = None
try:
    from processor_bts_creation_enhanced import BTSCreationService
    from sap_service import SAPService
    from aws_s3 import S3Service
    from email_service import EmailService
    import os

    # Initialize BTS Creation Service with all dependencies
    db_connection_string = (
        f"DRIVER={{ODBC Driver 18 for SQL Server}};"
        f"SERVER={config.DB_HOST};"
        f"DATABASE={config.DB_NAME};"
        f"UID={config.DB_USER};"
        f"PWD={config.DB_PASSWORD};"
        f"TrustServerCertificate=yes"
    )

    sap_service = SAPService(
        base_url=config.SAP_BASE_URL,
        username=config.SAP_USER,
        password=config.SAP_PASSWORD,
        client_id=config.SAP_CLIENT_ID,
        timeout=config.SAP_TIMEOUT,
        retries=config.SAP_RETRIES
    )

    s3_service = S3Service(
        access_key=config.AWS_ACCESS_KEY,
        secret_key=config.AWS_SECRET_KEY,
        bucket_name=config.AWS_S3_BUCKET,
        region=config.AWS_S3_REGION
    )

    email_service = EmailService(
        smtp_server=config.SMTP_SERVER,
        smtp_port=config.SMTP_PORT,
        username=config.SMTP_USERNAME,
        password=config.SMTP_PASSWORD,
        sender_email=config.SENDER_EMAIL
    )

    bts_service = BTSCreationService(
        db_connection_string=db_connection_string,
        sap_service=sap_service,
        s3_service=s3_service,
        email_service=email_service
    )
except Exception as e:
    log = get_logger("cwc-ocr-ftp")
    log.warn(f"⚠️  BTS integration unavailable: {str(e)}. Will skip BTS processing.")
    bts_service = None

# ═══════════════════════════════════════════════════════════════════════════
# CONFIGURE PYTHON LOGGING TO SHOW EVERYTHING TO CONSOLE
# ═══════════════════════════════════════════════════════════════════════════
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    stream=sys.stdout,
    force=True
)

# Suppress verbose debug logs from third-party libraries
logging.getLogger("botocore").setLevel(logging.WARNING)
logging.getLogger("boto3").setLevel(logging.WARNING)
logging.getLogger("urllib3").setLevel(logging.WARNING)
logging.getLogger("requests").setLevel(logging.WARNING)

log = get_logger("cwc-ocr-ftp")

# ═══════════════════════════════════════════════════════════════════════════
# DEBUG: Print to ensure logging is working
# ═══════════════════════════════════════════════════════════════════════════
print("\n" + "="*80, flush=True)
print("🚀 PROCESSOR STARTED - LOGGING ENABLED", flush=True)
print("="*80 + "\n", flush=True)
sys.stdout.flush()
SOURCE = "ftp"  # everything this processor picks up arrived via FTP


def _split_task_name(name: str):
    """Reverse ftp_server.py's "<task_id>__<original>" tagging. Returns
    (task_id, display_name); task_id is None if name isn't tagged (e.g. a
    file dropped onto the filesystem directly, or the rename failed)."""
    if "__" in name:
        prefix, rest = name.split("__", 1)
        if len(prefix) == 12 and all(c in "0123456789abcdef" for c in prefix):
            return prefix, rest
    return None, name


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


def _storage_path(path) -> str:
    """Path relative to the FTP root, e.g. "done/ab12__invoice.pdf". This is
    exactly what BTS_Backend passes to RETR when fetching the PDF to preview,
    so it must stay relative to STORAGE_DIR (which is the FTP root)."""
    return path.relative_to(config.STORAGE_DIR).as_posix()


def _unique_dest(dest_dir, name):
    dest = dest_dir / name
    if not dest.exists():
        return dest
    stem, suf = dest.stem, dest.suffix
    ts = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    return dest_dir / f"{stem}__{ts}{suf}"


def _log_extraction(flog, filename, data):
    """One structured log line for the extracted document.

    The context is a SUPERSET of the /extract response the web app receives:
    every key the frontend gets is carried through under the same name, plus the
    flattened extras this pipeline adds (file, reconciled, and the unpacked
    token/cost values the admin panel reads directly). Nothing is dropped."""
    usage = data.get("usage") or {}
    cost = data.get("cost") or {}
    conf = data.get("confidence") or {}
    timing = data.get("timing") or {}
    flog.info("OCR extracted", context={
        # ---- same shape as the /extract response ----
        "success": data.get("success"),
        "filename": data.get("filename") or filename,
        "source": data.get("source") or SOURCE,
        "fields": data.get("fields"),
        "confidence": conf,      # full per-field map (high/medium/low)
        "usage": usage,          # model + token counts, as returned
        "cost": cost,            # usd/inr + rate card, as returned
        "timing": timing,
        # ---- pipeline extras (kept: the admin panel reads these flattened) ----
        "file": filename,
        "reconciled": conf.get("reconciled"),
        "model": usage.get("model"),
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "total_tokens": usage.get("total_tokens"),
        "cost_usd": cost.get("usd"),
        "cost_inr": cost.get("inr"),
        "duration_s": timing.get("seconds"),
    })


class RateLimited(Exception):
    """Transient: provider quota/rate limit. The file goes back to incoming/."""


def _is_rate_limited(status_code, message) -> bool:
    m = (message or "").lower()
    return status_code == 429 or "429" in m or "quota" in m or "rate limit" in m or "resource_exhausted" in m


def _auth_headers() -> dict:
    """/extract sits behind require_auth. The scheduler has no user JWT, so it
    authenticates with the shared service token (allow-listed server-side to the
    extraction endpoints only)."""
    return {"X-Service-Token": config.OCR_SERVICE_TOKEN} if config.OCR_SERVICE_TOKEN else {}


def _call_ocr(path, trace_id, display_name):
    _pace()  # keep under MAX_RPM
    with open(path, "rb") as fh:
        resp = requests.post(
            config.OCR_API_URL,
            # Upload under the ORIGINAL filename, not path.name (which carries
            # our task-id prefix) — /extract echoes this back as data.filename,
            # and that's what lands in logs and the data-store record.
            files={"file": (display_name, fh, "application/pdf")},
            data={"trace_id": trace_id, "source": SOURCE},
            headers=_auth_headers(),
            timeout=config.OCR_TIMEOUT,
        )
    try:
        data = resp.json()
    except ValueError:
        data = {"success": False, "message": f"OCR API HTTP {resp.status_code} (non-JSON response)"}
    if resp.status_code != 200 or not data.get("success"):
        msg = data.get("message") or f"OCR API HTTP {resp.status_code}"
        if _is_rate_limited(resp.status_code, msg):
            raise RateLimited(msg)
        if resp.status_code in (401, 403):
            # Misconfiguration, not a bad document — say so plainly instead of
            # letting it read as an extraction failure.
            hint = ("OCR_SERVICE_TOKEN is not set in this pipeline's .env"
                    if not config.OCR_SERVICE_TOKEN
                    else "token rejected — must match OCR_SERVICE_TOKEN in the backend's .env")
            raise RuntimeError(f"Auth rejected by {config.OCR_API_URL} ({resp.status_code}): {msg}. {hint}")
        raise RuntimeError(msg)
    return data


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
    task_id, display_name = _split_task_name(name)
    if task_id is None:
        # No incoming/ record exists for this one (dropped onto the
        # filesystem directly, or ftp_server.py's tagging failed) — start
        # its record now, at pickup, instead of at FTP receipt.
        task_id = uuid.uuid4().hex[:12]
    trace_id = task_id  # same id: data-store record, log trace_id, on-disk prefix
    flog = get_logger("cwc-ocr-ftp").bind(trace_id=trace_id, source=SOURCE)
    proc = _unique_dest(config.PROCESSING_DIR, name)
    shutil.move(str(src), str(proc))
    # Report the path after every move: the file changes folder as it goes, and
    # BTS_Backend RETRs it over FTP by this path to preview it.
    proc_path = _storage_path(proc)
    data_store.record_processing(task_id, display_name, proc_path)
    flog.info("Processing file", context={"file": display_name, "source": SOURCE})
    try:
        # ═══════════════════════════════════════════════════════════════════════════
        # STEP 1: Call OCR API to extract invoice data
        # ═══════════════════════════════════════════════════════════════════════════
        data = _call_ocr(proc, trace_id, display_name)
        try:
            data_store.record_raw(task_id, data)
        except Exception as e:
            flog.warning("⚠️  Failed to save raw OCR response", error=e)
        _log_extraction(flog, display_name, data)

        # ═══════════════════════════════════════════════════════════════════════════
        # STEP 2: Extract and log GST/PAN (vendor identification for SAP lookup)
        # ═══════════════════════════════════════════════════════════════════════════
        fields = data.get("fields") or {}
        vendor_gstin = fields.get("vendor_gstin")
        vendor_pan = fields.get("vendor_pan")

        # Priority: GST over PAN
        vendor_id = vendor_gstin if vendor_gstin else vendor_pan
        vendor_id_type = "GST" if vendor_gstin else ("PAN" if vendor_pan else "NONE")

        flog.info(f"🔍 Vendor Identification - GST: {vendor_gstin} | PAN: {vendor_pan} | Using: {vendor_id_type} ({vendor_id})")

        # ═══════════════════════════════════════════════════════════════════════════
        # STEP 3: Check for duplicate invoices based on bill_number or invoice_number
        # ═══════════════════════════════════════════════════════════════════════════
        invoice_number = fields.get("invoice_number")
        bill_number = fields.get("bill_number")

        duplicate_match = data_store.check_duplicate(invoice_number, bill_number)
        if duplicate_match:
            # Duplicate found - move to duplicate/ folder
            flog.warn("📋 Duplicate invoice detected!", context={
                "invoice_number": invoice_number,
                "bill_number": bill_number,
                "existing_task_id": duplicate_match.get("task_id"),
                "existing_filename": duplicate_match.get("filename")
            })
            dest = _unique_dest(config.DUPLICATE_DIR, name)
            shutil.move(str(proc), str(dest))
            dup_path = _storage_path(dest)
            data_store.record_duplicate(task_id, display_name, data, dup_path)
            _retries.pop(name, None)

            # Record duplicate in FTP_INVOICES
            if bts_service:
                try:
                    file_size_kb = proc.stat().st_size // 1024 if proc.exists() else 0
                    bts_service.record_ftp_invoice(
                        bts_no=None,  # Duplicate, no BTS_NO assigned
                        original_filename=display_name,
                        file_path=str(dest),
                        file_size_kb=file_size_kb,
                        processing_duration_ms=0,
                        ocr_model=data.get("usage", {}).get("model", "unknown"),
                        ocr_cost_usd=float(data.get("cost", {}).get("usd", 0.0)),
                        ocr_cost_inr=float(data.get("cost", {}).get("inr", 0.0)),
                        vendor_lifnr=None,
                        vendor_id_type=vendor_id_type,
                        po_count=0,
                        po_auto_assigned=False,
                        po_list=None,
                        is_duplicate=True,
                        duplicate_of_bts_no=duplicate_match.get("task_id"),
                        trace_id=trace_id
                    )
                except Exception as e:
                    flog.warning("⚠️  Failed to record duplicate in FTP_INVOICES", error=e)

            flog.info("File marked as duplicate", context={
                "file": display_name, "source": SOURCE, "dest": str(dest.relative_to(config.STORAGE_DIR))
            })
            return "duplicate"

        # ═══════════════════════════════════════════════════════════════════════════
        # STEP 4: Call BTS Processing (vendor lookup via SAP, DB insert, etc.)
        # ═══════════════════════════════════════════════════════════════════════════
        if bts_service:
            flog.info("🔄 Starting BTS processing flow (vendor lookup, DB insert, notifications)")
            try:
                # Extract employee_id from filename (format: original_name_EMPID.pdf)
                created_by_emp_id = None
                if '_' in display_name:
                    # Get the part before the last dot
                    name_part = display_name.rsplit('.', 1)[0]
                    # Get everything after the last underscore
                    parts = name_part.split('_')
                    if len(parts) >= 2:
                        created_by_emp_id = parts[-1]
                        flog.info(f"👤 Extracted employee_id from filename: {created_by_emp_id}")

                # Entry type chosen by the uploader (FI / MM); None = auto-detect from SAP POs
                requested_entry_type = data_store.get_entry_type(task_id)
                flog.info(f"🏷️  Requested entry type: {requested_entry_type or 'auto (from SAP PO availability)'}")

                # Build complete invoice_data payload for BTS service
                invoice_data = {
                    "task_id": task_id,
                    "display_name": display_name,
                    "file_path": str(proc),
                    "fields": fields,
                    "vendor_gstin": vendor_gstin,
                    "vendor_pan": vendor_pan,
                    "vendor_id": vendor_id,
                    "vendor_id_type": vendor_id_type,
                    "ocr_response": data,  # Full OCR response for reference
                    "trace_id": trace_id,
                    "created_by_emp_id": created_by_emp_id,  # Employee ID from filename
                    "entry_type": requested_entry_type  # FI / MM chosen at upload, or None
                }

                # Call the complete 9-step BTS creation process
                bts_result = bts_service.process_invoice(invoice_data)

                # Check if BTS creation failed: None = vendor not found in SAP;
                # a dict with "error" = rejected for a known reason (e.g. MM
                # selected at upload but SAP has no PO for the vendor)
                if bts_result is None or bts_result.get("error"):
                    error_reason = (bts_result or {}).get("error") or "Vendor not found in SAP"
                    flog.error(f"❌ BTS creation failed - {error_reason}",
                              context={
                                  "file": display_name,
                                  "vendor_gstin": vendor_gstin,
                                  "vendor_pan": vendor_pan,
                                  "vendor_id_type": vendor_id_type,
                                  "error_code": (bts_result or {}).get("error_code"),
                                  "entry_type": requested_entry_type,
                                  "trace_id": trace_id
                              })
                    # Move to failed/ folder
                    dest = _unique_dest(config.FAILED_DIR, name)
                    shutil.move(str(proc), str(dest))
                    failed_path = _storage_path(dest)
                    data_store.record_failed(task_id, display_name,
                                            f"BTS creation failed: {error_reason}",
                                            failed_path, data=data)  # Pass extraction data
                    _retries.pop(name, None)

                    # Record failed invoice in FTP_INVOICES
                    try:
                        file_size_kb = proc.stat().st_size // 1024 if proc.exists() else 0
                        bts_service.record_ftp_invoice(
                            bts_no=None,
                            original_filename=display_name,
                            file_path=str(dest),
                            file_size_kb=file_size_kb,
                            processing_duration_ms=0,
                            ocr_model=data.get("usage", {}).get("model", "unknown"),
                            ocr_cost_usd=float(data.get("cost", {}).get("usd", 0.0)),
                            ocr_cost_inr=float(data.get("cost", {}).get("inr", 0.0)),
                            vendor_lifnr=(bts_result or {}).get("lifnr"),
                            vendor_id_type=vendor_id_type,
                            po_count=0,
                            po_auto_assigned=False,
                            po_list=None,
                            error_message=error_reason,
                            trace_id=trace_id
                        )
                    except Exception as e:
                        flog.warning("⚠️  Failed to record in FTP_INVOICES", error=e)

                    flog.info(f"File failed - {error_reason}", context={
                        "file": display_name, "source": SOURCE,
                        "dest": str(dest.relative_to(config.STORAGE_DIR))
                    })
                    return "failed"

                flog.info("✅ BTS processing completed", context={
                    "bts_no": bts_result.get("bts_no"),
                    "vendor_code": bts_result.get("vendor_code"),
                    "vendor_name": bts_result.get("vendor_name"),
                    "entry_type": bts_result.get("entry_type"),
                    "po_count": bts_result.get("po_count"),
                    "po_auto_assigned": bts_result.get("po_auto_assigned"),
                    "steps_completed": bts_result.get("steps_completed", 9)
                })

                # Record FTP invoice details for tracking
                try:
                    file_size_kb = proc.stat().st_size // 1024 if proc.exists() else 0
                    bts_service.record_ftp_invoice(
                        bts_no=bts_result.get("bts_no"),
                        original_filename=display_name,
                        file_path=str(proc),
                        file_size_kb=file_size_kb,
                        processing_duration_ms=0,  # Can be calculated if needed
                        ocr_model=data.get("usage", {}).get("model", "unknown"),
                        ocr_cost_usd=float(data.get("cost", {}).get("usd", 0.0)),
                        ocr_cost_inr=float(data.get("cost", {}).get("inr", 0.0)),
                        vendor_lifnr=bts_result.get("lifnr"),
                        vendor_id_type=bts_result.get("vendor_id_type"),
                        po_count=bts_result.get("po_count", 0),
                        po_auto_assigned=bts_result.get("po_auto_assigned", False),
                        po_list=bts_result.get("po_list"),
                        is_duplicate=False,
                        trace_id=trace_id
                    )
                    flog.info("📝 FTP invoice recorded in FTP_INVOICES table")
                except Exception as ftp_record_error:
                    flog.warning("⚠️  Failed to record FTP invoice details",
                                error=ftp_record_error,
                                context={"bts_no": bts_result.get("bts_no")})
                    # Continue processing even if FTP recording fails

            except Exception as bts_error:
                # Log BTS error and move to failed/
                flog.error("❌ BTS processing failed with exception",
                          error=bts_error,
                          context={
                              "file": display_name,
                              "error_type": type(bts_error).__name__,
                              "vendor_gstin": vendor_gstin,
                              "vendor_pan": vendor_pan,
                              "trace_id": trace_id
                          })
                # Move to failed/ folder
                dest = _unique_dest(config.FAILED_DIR, name)
                shutil.move(str(proc), str(dest))
                failed_path = _storage_path(dest)
                data_store.record_failed(task_id, display_name, str(bts_error), failed_path, data=data)  # Pass extraction data
                _retries.pop(name, None)
                flog.info("File moved to failed/", context={
                    "file": display_name, "source": SOURCE,
                    "dest": str(dest.relative_to(config.STORAGE_DIR))
                })
                return "failed"
        else:
            flog.info("⏭️  BTS integration not available (skipping vendor lookup, DB insert, notifications)")

        # ═══════════════════════════════════════════════════════════════════════════
        # STEP 5: Move file to done/ and update records
        # ═══════════════════════════════════════════════════════════════════════════
        dest = _unique_dest(config.DONE_DIR, name)
        shutil.move(str(proc), str(dest))
        done_path = _storage_path(dest)
        data_store.record_done(task_id, display_name, data, done_path)
        _retries.pop(name, None)
        flog.info("File done", context={"file": display_name, "source": SOURCE, "dest": str(dest.relative_to(config.STORAGE_DIR))})
        return "done"

    except RateLimited as e:
        attempt = _retries.get(name, 0) + 1
        _retries[name] = attempt
        if attempt > config.MAX_RETRIES:
            dest = _unique_dest(config.FAILED_DIR, name)
            shutil.move(str(proc), str(dest))
            failed_path = _storage_path(dest)
            data_store.record_failed(task_id, display_name, str(e), failed_path)
            _retries.pop(name, None)
            flog.error("File failed after retries", error=e, context={
                "file": display_name, "source": SOURCE, "attempts": attempt,
                "reason": "rate_limited", "dest": str(dest.relative_to(config.STORAGE_DIR)),
            })
            return "failed"
        # transient: put it BACK in incoming/ so it is retried after the cooldown
        back = _unique_dest(config.INCOMING_DIR, name)
        shutil.move(str(proc), str(back))
        back_path = _storage_path(back)
        data_store.record_requeued(task_id, display_name, back_path)
        flog.warn("Rate limited — requeued", context={
            "file": display_name, "source": SOURCE, "attempt": attempt,
            "max_retries": config.MAX_RETRIES, "cooldown_s": _cooldown_for(attempt),
            "detail": str(e)[:200],
        })
        return "rate_limited"

    except Exception as e:
        dest = _unique_dest(config.FAILED_DIR, name)
        shutil.move(str(proc), str(dest))
        failed_path = _storage_path(dest)
        data_store.record_failed(task_id, display_name, str(e), failed_path)
        _retries.pop(name, None)
        flog.error("File failed", error=e, context={"file": display_name, "source": SOURCE, "dest": str(dest.relative_to(config.STORAGE_DIR))})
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


# Set by SIGINT/SIGTERM so a scan in flight finishes before we exit, instead
# of being killed mid-file with a PDF stranded in processing/.
_stopping = threading.Event()


def _install_signal_handlers():
    def _stop(signum, _frame):
        log.info("Shutdown requested", context={"signal": signal.Signals(signum).name})
        _stopping.set()

    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, _stop)
    except ValueError:
        # Only the main thread may install handlers. If run_watch() is driven
        # from a worker thread, whoever owns the main thread is responsible for
        # setting _stopping — don't take the loop down over it.
        log.debug("Signal handlers not installed (not the main thread)")


def run_watch():
    """The scheduler. Scans incoming/ on a fixed POLL_INTERVAL cadence for as
    long as the process lives — this loop IS the cron, there is nothing
    external to configure or trigger."""
    config.ensure_dirs()
    _install_signal_handlers()
    log.info("Processor watching", context={
        "incoming": str(config.INCOMING_DIR),
        "poll_interval_s": config.POLL_INTERVAL,
        "ocr_url": config.OCR_API_URL,
        "cooldown_s": config.COOLDOWN_SECONDS,
        "max_retries": config.MAX_RETRIES,
    })
    next_tick = time.monotonic()
    while not _stopping.is_set():
        cooldown = 0
        try:
            _, cooldown = run_once()
        except Exception as e:
            log.error("Scan error", error=e)

        if cooldown:
            # Provider throttled us — hold off from now, ignoring the cadence.
            next_tick = time.monotonic() + cooldown
        else:
            # Advance on a fixed grid so a slow scan doesn't make every later
            # scan progressively late. If a scan overran one or more slots,
            # skip the missed ones rather than firing back-to-back to catch up.
            now = time.monotonic()
            missed = 0
            while next_tick <= now:
                next_tick += config.POLL_INTERVAL
                missed += 1
            if missed > 1:
                log.warn("Scan overran its slot", context={
                    "skipped_scans": missed - 1,
                    "poll_interval_s": config.POLL_INTERVAL,
                })

        # Interruptible sleep: a shutdown signal wakes us immediately.
        _stopping.wait(max(0.0, next_tick - time.monotonic()))

    log.info("Processor stopped")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "--watch"
    if mode == "--once":
        n, cd = run_once()
        log.info("Processed batch", context={"count": n, "cooldown_s": cd})
    else:
        run_watch()
