# 🏗️ CWC-OCR-FTP System Architecture

## System Overview

```
User Machines (FileZilla, FTP clients, Python scripts)
           │
           │ FTP Protocol :2121
           │ (cwcftp/cwcread/cwcmark users)
           │
           ▼
    ┌──────────────────┐
    │   FTP Server     │
    │  (pyftpdlib)     │
    └────────┬─────────┘
             │
             ▼
    ┌────────────────────────────────────────┐
    │  Shared File Storage                   │
    │  ├─ incoming/     (user uploads)       │
    │  ├─ processing/   (active OCR)         │
    │  ├─ done/         (completed ✅)       │
    │  ├─ failed/       (errors ❌)          │
    │  ├─ consumed/     (submitted marker)   │
    │  └─ data/tasks/   (JSON records)       │
    └────────┬─────────────────────────────┘
             │
             ▼
    ┌──────────────────────┐
    │  OCR Processor       │
    │  (watches incoming/) │
    └────────┬─────────────┘
             │
             │ HTTP POST /extract
             │ (Bearer token auth)
             │
             ▼
    ┌──────────────────────┐
    │  BTS_Backend :5001   │
    │  (Flask API)         │
    └────────┬─────────────┘
             │
             ▼
    ┌──────────────────────┐
    │  Claude API          │
    │  (Cloud OCR)         │
    └──────────────────────┘
```

## Data Flow Overview

**User Upload** → **FTP Store** → **Processor** → **OCR API** → **Results in done/**

1. **Upload**: User connects with FTP, puts invoice.pdf in `incoming/`
2. **Tag**: File gets unique ID (e.g., `a1b2c3d4e5f6__invoice.pdf`)
3. **Monitor**: Processor scans every 5 seconds
4. **Move**: File → `processing/` folder
5. **Extract**: HTTP call to `/extract` endpoint
6. **Result**: JSON saved, file → `done/` or `failed/`

## Key Accounts

| Account | Password | Permissions | Root Path | Use Case |
|---------|----------|-------------|-----------|----------|
| `cwcftp` | `cwcftp123` | Full (upload/download/delete) | `storage/` | Users uploading invoices |
| `cwcread` | `cwcread456` | Read-only | `storage/` | Admin downloading results |
| `cwcmark` | `cwcmark789` | Write to consumed/ only | `storage/consumed/` | Backend marking submitted |

## Configuration Required

From `.env`:
- `FTP_HOST=0.0.0.0` (listen on all interfaces)
- `FTP_PORT=2121` (non-privileged port)
- `LOG_STDOUT=true` (see processor logs)
- `FTP_BACKEND_API_URL=http://127.0.0.1:5001` (backend location)

## Performance

- **Processing time**: 25-65 seconds per invoice
- **Throughput**: 60-150 invoices/hour
- **Concurrent**: 1 processor (sequential)
- **Storage**: ~2-5 MB per invoice
- **Scan interval**: 5 seconds (configurable)

## Failure Handling

- Network timeout → Retry with exponential backoff (max 15min cooldown)
- Invalid PDF → Moved to `failed/`, marked with error
- Rate limit → Automatic cooldown and retry
- Files stuck → Admin can manually move to failed/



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


### What To Do
1. Start FTP server: `python ftp_server.py`
2. Start processor: `LOG_STDOUT=true python processor.py --watch`
3. Get your IP: `ipconfig getifaddr en0` (macOS)
4. Share IP with team: `ftp://192.168.x.x:2121`
5. Users upload PDFs to `incoming/` folder
6. Results appear in `done/` folder in 2-5 minutes
