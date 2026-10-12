"""
FTP file-monitor: an FTP server where people just dump PDFs.

Uploads land in storage/incoming/, which the processor watches. Runs on a
non-privileged port (2121 by default) so no sudo is required.

Run:  python ftp_server.py
Test: ftp -> host 127.0.0.1 port 2121, user/pass from .env, then `put invoice.pdf`
"""
import os
import uuid
import logging
from pathlib import Path
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

import config
import data_store
from cwc_logging import get_logger

# Route our events through the structured logger; keep pyftpdlib's own chatter
# off the console.
logging.getLogger("pyftpdlib").setLevel(logging.ERROR)
log = get_logger("ftp-ocr-server")


class DropHandler(FTPHandler):
    def on_file_received(self, file):
        # This fires for EVERY upload by any account, not just invoices —
        # BTS_Backend writes consume markers into consumed/ over FTP too.
        # Only files landing in incoming/ are invoices; tagging anything else
        # would rename it out from under its writer and create a phantom task.
        try:
            in_incoming = Path(file).resolve().parent == config.INCOMING_DIR.resolve()
        except OSError:
            in_incoming = False
        if not in_incoming:
            return

        original_name = os.path.basename(file)
        # Tag the file on disk with a short id (kept as the filename prefix)
        # so the processor can thread the SAME id through processing/done/
        # failed and into its log trace_id — one id, one record, no risk of
        # two same-named uploads colliding in the inbox.
        task_id = uuid.uuid4().hex[:12]
        stored_path = os.path.join(os.path.dirname(file), f"{task_id}__{original_name}")
        try:
            os.rename(file, stored_path)
        except OSError as e:
            log.error("Failed to tag incoming file", error=e, context={"path": original_name})
            task_id = None  # processor will assign a fresh id on pickup instead
        log.info("FTP file received", context={"path": original_name})
        if task_id:
            # Path relative to the FTP root, so BTS_Backend can RETR this exact
            # file over the same FTP server to preview it. It's reported again
            # at every transition, since the file moves between folders.
            storage_path = Path(stored_path).relative_to(config.STORAGE_DIR).as_posix()
            data_store.record_incoming(task_id, original_name, storage_path)

    def on_incomplete_file_received(self, file):
        log.warn("FTP incomplete upload discarded", context={"path": os.path.basename(file)})
        try:
            os.remove(file)
        except OSError:
            pass


def build_server() -> FTPServer:
    config.ensure_dirs()
    authorizer = DummyAuthorizer()
    # Root at the whole storage tree: upload into /incoming, fetch results from
    # /done and /failed. elradfmwMT = full perms (list/upload/download/rename/delete...).
    authorizer.add_user(
        config.FTP_USER, config.FTP_PASSWORD, str(config.FTP_ROOT),
        perm="elradfmwMT",
    )
    # Read-only account for service consumers (BTS_Backend and the admin panel
    # reading task records and original PDFs). "elr" = change dir, list,
    # retrieve — no write, rename or delete, so it can't damage the store.
    if config.FTP_READ_PASSWORD:
        authorizer.add_user(
            config.FTP_READ_USER, config.FTP_READ_PASSWORD, str(config.FTP_ROOT),
            perm="elr",
        )
        log.info("Read-only FTP account enabled", context={"user": config.FTP_READ_USER})
    else:
        log.warn("FTP_READ_PASSWORD not set — read-only account disabled; "
                 "BTS_Backend and the admin panel will not be able to read anything")

    # Write-scoped account, rooted at consumed/ ONLY, for BTS_Backend to mark a
    # task submitted. "elw" = change dir, list, store — no delete, no rename.
    # Rooting it here (not at FTP_ROOT) is the real containment: this
    # credential cannot even see the invoice folders.
    if config.FTP_MARK_PASSWORD:
        authorizer.add_user(
            config.FTP_MARK_USER, config.FTP_MARK_PASSWORD, str(config.CONSUMED_DIR),
            perm="elw",
        )
        log.info("Consume-marker FTP account enabled", context={"user": config.FTP_MARK_USER})
    else:
        log.warn("FTP_MARK_PASSWORD not set — consume markers disabled; submitted "
                 "invoices will keep reappearing in the OCR inbox")
    handler = DropHandler
    handler.authorizer = authorizer
    handler.banner = "CWC invoice FTP. Upload PDFs to /incoming; retrieve from /done or /failed."
    handler.passive_ports = range(config.FTP_PASV_MIN, config.FTP_PASV_MAX + 1)
    server = FTPServer((config.FTP_HOST, config.FTP_PORT), handler)
    server.max_cons = 64
    server.max_cons_per_ip = 16
    return server


if __name__ == "__main__":
    srv = build_server()
    log.info("FTP server started", context={
        "host": config.FTP_HOST,
        "port": config.FTP_PORT,
        "user": config.FTP_USER,
        "root": str(config.FTP_ROOT),
    })
    srv.serve_forever()
