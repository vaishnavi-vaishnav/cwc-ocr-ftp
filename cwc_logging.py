"""
Structured JSON logger for CWC services — same schema as Mock-Logging
(aws-starter/docs/logging-spec.md). Instead of writing to disk/console, it ships
log lines to the deployed ingest endpoint (batched POST on a background thread),
which validates them and writes them into CloudWatch.

Zero external deps (urllib). Usage:
    from cwc_logging import get_logger
    log = get_logger("cwc-ocr-ftp")
    log.info("OCR extracted", context={"file": name, "cost_inr": 0.19})
    log.error("OCR failed", error=exc, context={"file": name})
"""
from __future__ import annotations

import atexit
import json
import os
import queue
import subprocess
import sys
import threading
import traceback
import urllib.request
from datetime import datetime, timezone

# Master switch: when false, logs are NOT shipped to AWS. Everything else keeps
# working — logger calls are still valid, they just don't leave the process.
CLOUD_LOGS_ENABLED = os.getenv("CLOUD_LOGS_ENABLED", "true").lower() == "true"

# Ingest endpoint (the Mock-Logging web-log-ingest bridge -> CloudWatch).
INGEST_URL = os.getenv("LOG_INGEST_URL", "https://6c5akzhir5.execute-api.ap-south-1.amazonaws.com/")
APP_ENV = os.getenv("APP_ENV", "dev")


def _running_version() -> str:
    """The running checkout's short git SHA, so log lines tie back to the exact
    code that produced them without a version string someone has to remember to
    bump. No APP_VERSION to configure — whatever commit is checked out IS the
    version. Falls back to 'unknown' outside a git checkout (e.g. a packaged
    deploy with no .git directory)."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            capture_output=True, text=True, timeout=2,
        )
        sha = out.stdout.strip()
        return sha if out.returncode == 0 and sha else "unknown"
    except Exception:
        return "unknown"


APP_VERSION = _running_version()
LOG_LEVEL = os.getenv("LOG_LEVEL", "debug")
LOG_STDOUT = os.getenv("LOG_STDOUT", "false").lower() == "true"  # keep console quiet by default
_FLUSH_INTERVAL = float(os.getenv("LOG_FLUSH_INTERVAL", "1.5"))
_BATCH = int(os.getenv("LOG_BATCH", "20"))

_LEVELS = {"debug": 10, "info": 20, "warn": 30, "error": 40, "fatal": 50}
_q: "queue.Queue" = queue.Queue()
_SENTINEL = object()


def _now_iso() -> str:
    n = datetime.now(timezone.utc)
    return n.strftime("%Y-%m-%dT%H:%M:%S.") + f"{n.microsecond // 1000:03d}Z"


def _post(batch):
    if not batch or not INGEST_URL or not CLOUD_LOGS_ENABLED:
        return
    try:
        data = json.dumps(batch, default=str).encode("utf-8")
        req = urllib.request.Request(
            INGEST_URL, data=data,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        urllib.request.urlopen(req, timeout=6).read()
    except Exception as e:  # never let logging crash the app
        sys.stderr.write(f"[cwc_logging] ship failed: {e}\n")


def _worker():
    batch = []
    while True:
        try:
            item = _q.get(timeout=_FLUSH_INTERVAL)
        except queue.Empty:
            item = None
        if item is _SENTINEL:
            _post(batch)
            return
        if item is not None:
            batch.append(item)
        if batch and (len(batch) >= _BATCH or item is None):
            _post(batch)
            batch = []


_thread = threading.Thread(target=_worker, name="cwc-log-shipper", daemon=True)
_thread.start()


def _shutdown():
    _q.put(_SENTINEL)
    _thread.join(timeout=8)


atexit.register(_shutdown)


class StructuredLogger:
    def __init__(self, service: str, env: str | None = None, version: str | None = None):
        self.service = service
        self.env = env or APP_ENV
        self.version = version or APP_VERSION
        self._bound: dict = {}

    def bind(self, **fields) -> "StructuredLogger":
        self._bound.update({k: v for k, v in fields.items() if v is not None})
        return self

    def _emit(self, level, message, context=None, error=None, http=None):
        if _LEVELS[level] < _LEVELS.get(LOG_LEVEL, 10):
            return
        entry = {
            "timestamp": _now_iso(),
            "level": level,
            "message": message,
            "service": self.service,
            "env": self.env,
            "version": self.version,
        }
        entry.update(self._bound)
        if context:
            entry["context"] = context
        if http:
            entry["http"] = http
        if error is not None:
            if isinstance(error, BaseException):
                entry["error"] = {
                    "type": type(error).__name__,
                    "message": str(error),
                    "code": getattr(error, "code", None),
                    "stack": "".join(traceback.format_exception(type(error), error, error.__traceback__)),
                }
            else:
                entry["error"] = error
        if LOG_STDOUT:
            sys.stdout.write(json.dumps(entry, default=str, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        if CLOUD_LOGS_ENABLED:
            _q.put(entry)

    def debug(self, m, **k): self._emit("debug", m, **k)
    def info(self, m, **k):  self._emit("info", m, **k)
    def warn(self, m, **k):  self._emit("warn", m, **k)
    def error(self, m, **k): self._emit("error", m, **k)
    def fatal(self, m, **k): self._emit("fatal", m, **k)

    # stdlib-logging-style aliases (api.py / processor.py call these)
    warning = warn
    exception = error


def get_logger(service: str, **kw) -> StructuredLogger:
    return StructuredLogger(service, **kw)
