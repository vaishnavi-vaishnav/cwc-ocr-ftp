# FTP → OCR Invoice Pipeline

People drop PDFs on an **FTP** server; a **processor** picks them up, runs them
through the **BTS_Backend OCR** (Gemini), **logs the extracted data to the console**,
and sorts each file into a local **done/** or **failed/** folder. Everything stays on
the **local filesystem** — no object storage. Results are retrievable over the same FTP.

```
          FTP put                 poll (stable?)            OCR API                 sort
 user ───────────────▶ incoming/ ───────────▶ processing/ ─────────▶ (console log) ─────▶ done/ | failed/
                          ▲                                                                    │
                          └──────────────── same FTP server also serves ◀─────────────────────┘
```

## Folders (`storage/`)
| Folder | Meaning |
|---|---|
| `incoming/` | FTP drop zone — users upload here |
| `processing/` | in-flight (moved out of incoming while OCR runs) |
| `done/` | successfully processed (final) |
| `failed/` | OCR errored (final) |

The OCR extracted fields + tokens + INR cost are **printed to the processor console**
(not saved to disk, per current spec).

## Prerequisites
1. **OCR API running** (in the BTS_Backend repo, branch `feature/ocr-v2`):
   ```bash
   cd ../BTS_Backend && source .venv/bin/activate
   # needs GEMINI_API_KEY in BTS_Backend/.env
   python app/ocr_api.py            # serves http://127.0.0.1:8090
   ```
2. This repo's deps:
   ```bash
   python3.13 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   ```

## Run

**Terminal 1 — FTP server** (people drop PDFs here):
```bash
source .venv/bin/activate
python ftp_server.py            # ftp://<host>:2121  user=cwcftp pass=cwcftp123
```

**Terminal 2 — processor** (schedules itself, scans every 5s):
```bash
source .venv/bin/activate
python processor.py             # or: python processor.py --once  (single pass, for debugging)
```

## Scheduling
The processor **owns its own schedule**. `run_watch()` scans `incoming/` on a
fixed `POLL_INTERVAL` (5s) cadence for as long as the process is alive — there is
no OS cron entry, no EventBridge rule, no Lambda, nothing external to trigger or
configure. Just keep the process running.

- The cadence is a **fixed grid**, so a slow scan doesn't make every later scan
  progressively late; if a scan overruns its slot the missed ticks are skipped
  (logged as `Scan overran its slot`) rather than fired back-to-back.
- On a provider rate-limit the loop backs off for the cooldown instead, then
  resumes the normal cadence.
- `SIGINT`/`SIGTERM` shut it down **gracefully**: the in-flight scan finishes
  first, so no PDF is stranded in `processing/`. That makes it safe to run under
  systemd / launchd / a container with automatic restart.

```ini
# systemd example — restart on failure, stop cleanly on SIGTERM
[Service]
WorkingDirectory=/path/to/ftp-ocr-pipeline
ExecStart=/path/to/ftp-ocr-pipeline/.venv/bin/python processor.py
Restart=always
```

## Upload a PDF (test)
```bash
curl -T invoice.pdf ftp://cwcftp:cwcftp123@127.0.0.1:2121/incoming/
# or classic ftp: `cd incoming` then `put invoice.pdf`
```

Watch the processor console for the extracted invoice fields, tokens, and ₹ cost, then
find the PDF in `storage/done/` (or `storage/failed/`).

## Config
All via `.env` (see `.env.example`): FTP host/port/creds, `OCR_API_URL`,
`POLL_INTERVAL`, `STABILITY_SECONDS` (how long a file must sit idle before it's
considered a complete upload).

## Notes
- The processor only picks up files that have been **idle for `STABILITY_SECONDS`**,
  so a PDF still being uploaded over FTP isn't grabbed half-written.
- OCR is reused, not reimplemented: the processor POSTs each file to
  `BTS_Backend/app/ocr_api.py`, which wraps `build/extraction.py` (unified Gemini).
