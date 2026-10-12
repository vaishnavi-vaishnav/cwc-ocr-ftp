"""Local JSON-file record store for the employee FTP-inbox UI.

The `storage/{incoming,processing,done,failed}` folders already ARE the
status state machine (folder membership = status) and file mtime/ctime
already give created/updated timestamps for free. The one thing that isn't
on disk anywhere is the extraction result (fields/confidence/cost) once a
file finishes — that's what this module persists, alongside a small index
BTS_Backend can read in one shot for the list view.

Layout under config.DATA_DIR:
  index.json       - array of light summaries (task_id/filename/status/
                     created_at/updated_at). The ONLY file the inbox list
                     view needs to read — no directory scans, no opening
                     every task's full record just to render a table.
  tasks/<id>.json  - one full record per task. Written at done/failed with
                     fields/confidence/usage/cost/timing; read on-demand by
                     BTS_Backend when an employee opens Review.

Every task is keyed by a short id assigned at FTP-receipt time (see
ftp_server.py) and threaded through the whole lifecycle unchanged — the same
id becomes the processor's log trace_id, so a record here, a task_id in the
UI, and a trace_id in CloudWatch all refer to the same upload.

All writes are atomic (temp file + os.replace) so a reader never sees a
half-written file, and index.json updates take a file lock since
ftp_server.py and processor.py are separate processes that can both write it.
"""
from __future__ import annotations

import json
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import config

if os.name == "nt":
    import msvcrt
else:
    import fcntl


def _now_iso() -> str:
    n = datetime.now(timezone.utc)
    return n.strftime("%Y-%m-%dT%H:%M:%S.") + f"{n.microsecond // 1000:03d}Z"


def _atomic_write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(obj, f, default=str)
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _task_path(task_id: str) -> Path:
    return config.TASKS_DIR / f"{task_id}.json"


def _read_task(task_id: str) -> dict | None:
    p = _task_path(task_id)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def _index_lock():
    config.DATA_DIR.mkdir(parents=True, exist_ok=True)
    fh = open(config.DATA_DIR / ".index.lock", "a+")
    if os.name == "nt":
        # msvcrt locks a byte range from the current position; LK_LOCK gives up
        # after ~10s of retries, so keep retrying until the other process lets go.
        fh.seek(0)
        while True:
            try:
                msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
                break
            except OSError:
                continue
    else:
        fcntl.flock(fh, fcntl.LOCK_EX)
    return fh


def _index_unlock(fh) -> None:
    try:
        if os.name == "nt":
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    finally:
        fh.close()


def _update_index(task_id: str, fields: dict) -> None:
    lock = _index_lock()
    try:
        entries = []
        if config.DATA_DIR.joinpath("index.json").exists():
            try:
                entries = json.loads((config.DATA_DIR / "index.json").read_text())
            except (OSError, ValueError):
                entries = []
        for e in entries:
            if e.get("task_id") == task_id:
                e.update(fields)
                break
        else:
            entries.append({"task_id": task_id, **fields})
        _atomic_write_json(config.DATA_DIR / "index.json", entries)
    finally:
        _index_unlock(lock)


def _write(task_id: str, status: str, filename: str, extra: dict | None = None) -> None:
    now = _now_iso()
    record = _read_task(task_id) or {"task_id": task_id, "filename": filename, "created_at": now}
    record["filename"] = filename
    record["status"] = status
    record["updated_at"] = now
    if extra:
        record.update(extra)
    _atomic_write_json(_task_path(task_id), record)
    _update_index(task_id, {
        "filename": record["filename"], "status": status,
        "created_at": record["created_at"], "updated_at": now,
    })


def record_incoming(task_id: str, filename: str, storage_path: str | None = None) -> None:
    """A new file just landed via FTP (or the processor found one with no
    prior record — e.g. dropped onto the filesystem directly)."""
    _write(task_id, "incoming", filename, {"storage_path": storage_path} if storage_path else None)


def record_processing(task_id: str, filename: str, storage_path: str | None = None) -> None:
    _write(task_id, "processing", filename, {"storage_path": storage_path} if storage_path else None)


def record_requeued(task_id: str, filename: str, storage_path: str | None = None) -> None:
    """Sent back to incoming/ after a transient rate limit; created_at is
    preserved (this is NOT a new upload)."""
    _write(task_id, "incoming", filename, {"storage_path": storage_path} if storage_path else None)


def record_done(task_id: str, filename: str, data: dict, storage_path: str | None = None) -> None:
    """data is the /extract response — same shape processor.py's
    _log_extraction ships to CloudWatch, persisted here for Review."""
    fields = data.get("fields") or {}

    # Extract key fields for top-level access (quick summary)
    extracted_summary = {
        "vendor_name": fields.get("vendor_name"),
        "bill_no": fields.get("invoice_number") or fields.get("bill_number"),
        "invoice_date": fields.get("invoice_date"),
        "gst_no": fields.get("vendor_gstin"),
        "pan_no": fields.get("vendor_pan"),
        "tax": fields.get("total_tax"),
        "invoice_amount": fields.get("invoice_amount") or fields.get("base_amount"),
    }

    extra = {
        "fields": data.get("fields"),
        "confidence": data.get("confidence"),
        "usage": data.get("usage"),
        "cost": data.get("cost"),
        "timing": data.get("timing"),
        "processed_at": _now_iso(),  # Add processing timestamp
        **extracted_summary,  # Include extracted key fields at top level
    }
    if storage_path:
        extra["storage_path"] = storage_path
    _write(task_id, "done", data.get("filename") or filename, extra)


def record_failed(task_id: str, filename: str, error_message: str, storage_path: str | None = None, data: dict | None = None) -> None:
    """Record a failed task. Optionally includes extracted data if partial extraction succeeded."""
    extra = {"error": str(error_message)[:500]}

    # If partial extraction data is available, extract key fields
    if data:
        fields = data.get("fields") or {}
        extracted_summary = {
            "vendor_name": fields.get("vendor_name"),
            "bill_no": fields.get("invoice_number") or fields.get("bill_number"),
            "invoice_date": fields.get("invoice_date"),
            "gst_no": fields.get("vendor_gstin"),
            "pan_no": fields.get("vendor_pan"),
            "tax": fields.get("total_tax"),
            "invoice_amount": fields.get("invoice_amount") or fields.get("base_amount"),
        }
        extra.update({
            "fields": data.get("fields"),
            "confidence": data.get("confidence"),
            "usage": data.get("usage"),
            "cost": data.get("cost"),
            "timing": data.get("timing"),
            "processed_at": _now_iso(),
            **extracted_summary,
        })

    if storage_path:
        extra["storage_path"] = storage_path
    _write(task_id, "failed", filename, extra)


def record_duplicate(task_id: str, filename: str, data: dict, storage_path: str | None = None) -> None:
    """Mark a file as a duplicate based on invoice_number or bill_number."""
    fields = data.get("fields") or {}

    # Extract key fields for top-level access (quick summary)
    extracted_summary = {
        "vendor_name": fields.get("vendor_name"),
        "bill_no": fields.get("invoice_number") or fields.get("bill_number"),
        "invoice_date": fields.get("invoice_date"),
        "gst_no": fields.get("vendor_gstin"),
        "pan_no": fields.get("vendor_pan"),
        "tax": fields.get("total_tax"),
        "invoice_amount": fields.get("invoice_amount") or fields.get("base_amount"),
    }

    extra = {
        "fields": data.get("fields"),
        "confidence": data.get("confidence"),
        "usage": data.get("usage"),
        "cost": data.get("cost"),
        "timing": data.get("timing"),
        "processed_at": _now_iso(),  # Add processing timestamp
        **extracted_summary,  # Include extracted key fields at top level
    }
    if storage_path:
        extra["storage_path"] = storage_path
    _write(task_id, "duplicate", data.get("filename") or filename, extra)


def check_duplicate(invoice_number: str | None, bill_number: str | None) -> dict | None:
    """Check if invoice_number or bill_number already exists in done/ folder.

    Returns: dict with matching task if found, None otherwise
    """
    if not invoice_number and not bill_number:
        return None

    try:
        index_path = config.DATA_DIR / "index.json"
        if not index_path.exists():
            return None

        entries = json.loads(index_path.read_text())

        for entry in entries:
            # Only check done invoices
            if entry.get("status") != "done":
                continue

            # Read the full task record to get extracted fields
            task_id = entry.get("task_id")
            if not task_id:
                continue

            task = _read_task(task_id)
            if not task:
                continue

            fields = task.get("fields") or {}
            existing_invoice_num = fields.get("invoice_number")
            existing_bill_num = fields.get("bill_number")

            # Check if either invoice_number or bill_number matches
            if invoice_number and existing_invoice_num and invoice_number.lower().strip() == existing_invoice_num.lower().strip():
                return task
            if bill_number and existing_bill_num and bill_number.lower().strip() == existing_bill_num.lower().strip():
                return task

        return None
    except (OSError, ValueError, json.JSONDecodeError):
        return None
