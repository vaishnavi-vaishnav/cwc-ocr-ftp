# Integration Code for processor.py

This document shows the exact code changes needed to integrate BTS processing into the existing processor.py

## Option 1: Minimal Integration (Recommended)

### Step 1: Add Import at Top of processor.py

Add this line after the existing imports (around line 37):

```python
# Add after: from cwc_logging import get_logger
from bts_integration import process_with_bts, cleanup
```

Full context:
```python
import requests

import config
import data_store
from cwc_logging import get_logger
from bts_integration import process_with_bts, cleanup  # ← ADD THIS LINE

log = get_logger("ftp-ocr-processor")
SOURCE = "ftp"
```

### Step 2: Add BTS Processing to process_one() Function

Find the `process_one(src)` function (starts around line 196) and modify it:

**BEFORE** (lines 214-222):
```python
def process_one(src):
    """Returns "done" | "failed" | "rate_limited" (file returned to incoming/)."""
    name = src.name
    task_id, display_name = _split_task_name(name)
    if task_id is None:
        task_id = uuid.uuid4().hex[:12]
    trace_id = task_id
    flog = get_logger("ftp-ocr-processor").bind(trace_id=trace_id, source=SOURCE)
    proc = _unique_dest(config.PROCESSING_DIR, name)
    shutil.move(str(src), str(proc))
    proc_path = _storage_path(proc)
    data_store.record_processing(task_id, display_name, proc_path)
    flog.info("Processing file", context={"file": display_name, "source": SOURCE})
    try:
        data = _call_ocr(proc, trace_id, display_name)
        _log_extraction(flog, display_name, data)
        dest = _unique_dest(config.DONE_DIR, name)
        shutil.move(str(proc), str(dest))
        done_path = _storage_path(dest)
        data_store.record_done(task_id, display_name, data, done_path)
```

**AFTER** (with BTS integration):
```python
def process_one(src):
    """Returns "done" | "failed" | "rate_limited" (file returned to incoming/)."""
    name = src.name
    task_id, display_name = _split_task_name(name)
    if task_id is None:
        task_id = uuid.uuid4().hex[:12]
    trace_id = task_id
    flog = get_logger("ftp-ocr-processor").bind(trace_id=trace_id, source=SOURCE)
    proc = _unique_dest(config.PROCESSING_DIR, name)
    shutil.move(str(src), str(proc))
    proc_path = _storage_path(proc)
    data_store.record_processing(task_id, display_name, proc_path)
    flog.info("Processing file", context={"file": display_name, "source": SOURCE})
    try:
        data = _call_ocr(proc, trace_id, display_name)
        _log_extraction(flog, display_name, data)
        
        # ============================================
        # BTS INVOICE PROCESSING (NEW)
        # ============================================
        try:
            bts_result = process_with_bts(str(proc), data)
            if bts_result:
                if bts_result['status'] == 'SUCCESS':
                    flog.info("BTS processing successful", context={
                        "bts_no": bts_result.get('bts_no'),
                        "vendor": bts_result.get('vendor_name'),
                        "entry_type": bts_result.get('entry_type'),
                        "s3_url": bts_result.get('s3_url')
                    })
                else:
                    flog.warning("BTS processing failed", context={
                        "error": bts_result.get('error', 'Unknown error')
                    })
            else:
                flog.warning("BTS processing skipped - OCR data invalid")
        except Exception as e:
            flog.error("BTS processing exception", error=str(e))
        # ============================================
        
        dest = _unique_dest(config.DONE_DIR, name)
        shutil.move(str(proc), str(dest))
        done_path = _storage_path(dest)
        data_store.record_done(task_id, display_name, data, done_path)
```

### Step 3: Add Cleanup on Exit

Add cleanup at the end of main processing loop or signal handlers (around line 280+):

```python
def run_watch():
    """Continuous monitoring loop."""
    # ... existing code ...
    try:
        while True:
            run_once()
            time.sleep(config.POLL_INTERVAL)
    except KeyboardInterrupt:
        print("Shutting down...")
        cleanup()  # ← ADD THIS LINE
        sys.exit(0)
```

---

## Option 2: Full Standalone Integration

If you prefer to keep processor.py untouched, create a new file:

### Create bts_runner.py

```python
#!/usr/bin/env python3
"""
Standalone BTS Invoice Processor
Monitors done/ folder and processes invoices for BTS workflow
Run as: python3 bts_runner.py --once   (single pass)
    or: python3 bts_runner.py --watch  (continuous)
    or: python3 bts_runner.py           (defaults to --watch)
"""

import sys
import time
import logging
from pathlib import Path

import config
import data_store
from cwc_logging import get_logger
from bts_integration import process_with_bts, cleanup

log = get_logger("bts-runner")


def process_done_folder():
    """Process all files in done/ folder for BTS workflow"""
    config.ensure_dirs()
    
    done_dir = config.DONE_DIR
    if not done_dir.exists():
        log.warning(f"Done directory does not exist: {done_dir}")
        return 0
    
    processed_count = 0
    pdf_files = sorted(done_dir.glob("*.pdf"))
    
    if not pdf_files:
        log.info("No PDF files in done/ folder")
        return 0
    
    log.info(f"Found {len(pdf_files)} files to process for BTS")
    
    for pdf_file in pdf_files:
        try:
            task_id = pdf_file.name.split("__")[0]
            
            # Get task record
            task_record = data_store.get_task(task_id)
            if not task_record:
                log.warning(f"No task record for: {pdf_file.name}")
                continue
            
            # Check if already processed for BTS
            if task_record.get('bts_processed'):
                log.debug(f"Already processed for BTS: {pdf_file.name}")
                continue
            
            # Extract OCR data
            ocr_data = task_record.get('data', {})
            if not ocr_data.get('success'):
                log.warning(f"OCR extraction unsuccessful: {pdf_file.name}")
                continue
            
            # Process with BTS
            log.info(f"🚀 Processing for BTS: {pdf_file.name}")
            result = process_with_bts(str(pdf_file), ocr_data)
            
            # Update task record
            if result:
                task_record['bts_result'] = result
                task_record['bts_processed'] = True
                data_store.update_task(task_id, task_record)
                
                if result['status'] == 'SUCCESS':
                    log.info(f"✅ BTS processed: {pdf_file.name} -> BTS_NO {result.get('bts_no')}")
                    processed_count += 1
                else:
                    log.error(f"❌ BTS failed: {pdf_file.name} -> {result.get('error')}")
            else:
                log.error(f"❌ BTS processing returned None: {pdf_file.name}")
        
        except Exception as e:
            log.error(f"Exception processing {pdf_file.name}: {str(e)}", exc_info=True)
    
    return processed_count


def run_once():
    """Single pass - process pending invoices"""
    log.info("=" * 60)
    log.info("Starting BTS batch processing (single pass)")
    log.info("=" * 60)
    
    count = process_done_folder()
    
    log.info("=" * 60)
    log.info(f"BTS batch processing complete: {count} files processed")
    log.info("=" * 60)
    
    return count


def run_watch(interval: int = 300):
    """Continuous monitoring with interval (default 5 minutes)"""
    log.info(f"Starting BTS continuous monitoring (interval: {interval}s)")
    
    try:
        while True:
            try:
                process_done_folder()
            except Exception as e:
                log.error(f"Error in processing loop: {str(e)}", exc_info=True)
            
            time.sleep(interval)
    
    except KeyboardInterrupt:
        log.info("Monitoring stopped by user")
    
    finally:
        cleanup()


def main():
    config.ensure_dirs()
    
    mode = sys.argv[1] if len(sys.argv) > 1 else "--watch"
    
    if mode == "--once":
        run_once()
    elif mode == "--watch" or mode == "-w":
        run_watch()
    else:
        print(f"Usage: python3 {sys.argv[0]} [--once|--watch|-w]")
        print("  --once : Single pass then exit")
        print("  --watch: Continuous monitoring (default, 5-min interval)")
        sys.exit(1)


if __name__ == "__main__":
    main()
```

### Add to Cron

```bash
# Run every hour at :00
0 * * * * cd /Users/vaishnavivaishnav/Documents/projects/Accenture/BTS/cwc-ocr-ftp && source venv/bin/activate && python3 bts_runner.py --once >> logs/bts_runner.log 2>&1

# Or run every 30 minutes
*/30 * * * * cd /Users/vaishnavivaishnav/Documents/projects/Accenture/BTS/cwc-ocr-ftp && source venv/bin/activate && python3 bts_runner.py --once >> logs/bts_runner.log 2>&1
```

---

## Comparison of Approaches

| Aspect | Option 1 (Modify processor.py) | Option 2 (Standalone) |
|--------|-------------------------------|----------------------|
| **Integration** | Direct integration in processor flow | Runs independently after OCR |
| **Complexity** | Minimal changes (just add 30 lines) | Separate script to maintain |
| **Performance** | Processes immediately after OCR | Processes in batch later |
| **Timing** | Real-time (per-file) | Delayed (every 5-30 min) |
| **Coupling** | Tight to processor flow | Loose, independent |
| **Recommended** | ✅ Yes | For delayed processing |

**Recommendation**: Use **Option 1** for real-time processing, or **Option 2** if you need decoupled processing.

---

## Testing Integration

### Test 1: With Option 1 (Modified processor.py)

```bash
# Run processor normally
python3 processor.py

# Drop test PDF in incoming/
# Monitor logs for BTS processing output
tail -f logs/bts_runner.log  # if enabled
```

### Test 2: With Option 2 (Standalone)

```bash
# First run processor to extract OCR
python3 processor.py --once

# Then run BTS processor
python3 bts_runner.py --once

# Watch logs
tail -f logs/bts_runner.log
```

### Verify Processing

```python
# Check database for inserted invoice
from database import Database
import config

db = Database(config.DB_CONNECTION_STRING)
db.ensure_connection()

# Query last inserted invoice
cursor = db.connection.cursor()
cursor.execute("SELECT TOP 1 BTS_NO, bill_No, VENDOR_NAME, ENTRY_TYPE FROM invoice_entries ORDER BY BTS_ENTRY_DATE DESC")
result = cursor.fetchone()

if result:
    bts_no, bill_no, vendor_name, entry_type = result
    print(f"✅ Last invoice: BTS_NO={bts_no}, Vendor={vendor_name}, Type={entry_type}")
else:
    print("❌ No invoices found in database")

cursor.close()
db.close()
```

---

## Debugging Tips

### Enable Verbose Logging

Add to config.py:
```python
LOG_LEVEL = os.getenv("LOG_LEVEL", "DEBUG")  # Change to DEBUG for verbose logs
```

Then set in .env:
```
LOG_LEVEL=DEBUG
```

### Check BTS Processing Logs

```bash
# If using Option 1 (processor.py logs)
grep "BTS" logs/ftp_ocr_processor.log

# If using Option 2 (standalone logs)
tail -50 logs/bts_runner.log
```

### Verify Database Inserts

```python
from database import Database
import config

db = Database(config.DB_CONNECTION_STRING)
db.ensure_connection()

cursor = db.connection.cursor()

# Count invoices by entry type
cursor.execute("SELECT ENTRY_TYPE, COUNT(*) FROM invoice_entries GROUP BY ENTRY_TYPE")
for row in cursor.fetchall():
    entry_type, count = row
    print(f"{entry_type}: {count} invoices")

cursor.close()
db.close()
```

---

## Next Steps

1. Choose Option 1 or 2
2. Copy the relevant code
3. Test with a sample invoice
4. Monitor logs for errors
5. Deploy to production
6. Set up cron job if using Option 2

For questions, refer to INTEGRATION_GUIDE.md or IMPLEMENTATION_SUMMARY.md
