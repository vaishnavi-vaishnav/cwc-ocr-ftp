"""
FTP file-monitor: an FTP server where people just dump PDFs.

Uploads land in storage/incoming/, which the processor watches. Runs on a
non-privileged port (2121 by default) so no sudo is required.

Run:  python ftp_server.py
Test: ftp -> host 127.0.0.1 port 2121, user/pass from .env, then `put invoice.pdf`
"""
import os
import logging
from pyftpdlib.authorizers import DummyAuthorizer
from pyftpdlib.handlers import FTPHandler
from pyftpdlib.servers import FTPServer

import config
from cwc_logging import get_logger

# Route our events through the structured logger; keep pyftpdlib's own chatter
# off the console.
logging.getLogger("pyftpdlib").setLevel(logging.ERROR)
log = get_logger("ftp-ocr-server")


class DropHandler(FTPHandler):
    def on_file_received(self, file):
        log.info("FTP file received", context={"path": os.path.basename(file)})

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
