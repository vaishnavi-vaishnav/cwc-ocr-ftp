# BTS Integration Guide for cwc-ocr-ftp

## Overview

The cwc-ocr-ftp project now includes BTS invoice processing integration. The existing FTP→OCR pipeline has been enhanced with:

1. **Database operations** (invoice_entries, users, ZBTS_M_DOCUMENTS, GemPaymentTransactions)
2. **SAP OData integration** (vendor lookup via GST/PAN)
3. **AWS S3 document upload**
4. **Email notifications** (for FI type invoices)

## Integration with existing processor.py

The existing `processor.py` handles the FTP→OCR workflow. We've created a separate integration layer that hooks into it after OCR extraction.

### Option 1: Modify processor.py (Recommended)

Edit `processor.py` and add BTS processing in the `process_one()` function:

```python
# At the top of processor.py, add import:
from bts_integration import process_with_bts

# In the process_one() function, after _call_ocr() succeeds, add:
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
        
        # ======= ADD THIS: BTS Processing =======
        bts_result = process_with_bts(str(proc), data)
        if bts_result and bts_result['status'] == 'SUCCESS':
            flog.info("BTS processing successful", context={
                "bts_no": bts_result['bts_no'],
                "vendor": bts_result['vendor_name'],
                "entry_type": bts_result['entry_type']
            })
        else:
            flog.warning("BTS processing failed", context={
                "error": bts_result.get('error') if bts_result else "Unknown error"
            })
        # ========================================
        
        dest = _unique_dest(config.DONE_DIR, name)
        shutil.move(str(proc), str(dest))
        done_path = _storage_path(dest)
        data_store.record_done(task_id, display_name, data, done_path)
        _retries.pop(name, None)
        flog.info("File done", context={"file": display_name, "source": SOURCE, "dest": str(dest.relative_to(config.STORAGE_DIR))})
        return "done"
    
    # ... rest of the function remains the same
```

### Option 2: Standalone script

Alternatively, run BTS processing as a separate step:

```python
# bts_runner.py - Standalone runner

from pathlib import Path
import logging
from cwc_logging import get_logger
from bts_integration import process_with_bts, cleanup
import data_store
import config

log = get_logger("bts-runner")

def process_bts_batch():
    """Process all files in done/ folder that haven't been processed for BTS"""
    config.ensure_dirs()
    
    done_dir = config.DONE_DIR
    if not done_dir.exists():
        return
    
    for pdf_file in sorted(done_dir.glob("*.pdf")):
        try:
            # Load OCR data from task record
            task_id = pdf_file.name.split("__")[0]
            task_record = data_store.get_task(task_id)
            
            if not task_record:
                log.warning(f"No task record for: {pdf_file.name}")
                continue
            
            ocr_data = task_record.get('data', {})
            
            if ocr_data.get('bts_processed'):
                log.info(f"Already processed for BTS: {pdf_file.name}")
                continue
            
            # Process with BTS
            result = process_with_bts(str(pdf_file), ocr_data)
            
            # Update task record
            if result:
                task_record['bts_result'] = result
                task_record['bts_processed'] = True
                data_store.update_task(task_id, task_record)
                log.info(f"✅ BTS processing complete: {pdf_file.name}")
            
        except Exception as e:
            log.error(f"Error processing {pdf_file.name}: {str(e)}")
    
    cleanup()

if __name__ == "__main__":
    process_bts_batch()
```

Run with: `python3 bts_runner.py --once` or in cron: `0 * * * * python3 bts_runner.py`

## Environment Setup

1. **Install dependencies**:
```bash
pip install -r requirements.txt
```

2. **Configure .env** with:
   - Database credentials (CWCBTS)
   - SAP OData credentials
   - AWS S3 credentials
   - SendGrid email credentials

3. **Verify database connection**:
```python
from database import Database
import config

db = Database(config.DB_CONNECTION_STRING)
if db.connection:
    print("✅ Database connected")
    db.close()
```

4. **Verify SAP connection**:
```python
from sap_service import SAPService
import config

sap = SAPService(
    base_url=config.SAP_BASE_URL,
    username=config.SAP_USER,
    password=config.SAP_PASSWORD,
    client_id=config.SAP_CLIENT_ID
)
# Test a vendor lookup
vendor_code = sap.get_vendor_code(
    gst_number="27ABCDE1234F1Z5"
)
print(f"Vendor code: {vendor_code}")
```

## File Structure After Integration

```
cwc-ocr-ftp/
├── processor.py              ← Existing (with BTS hook added)
├── config.py                 ← Updated (added DB/SAP/S3/Email config)
├── database.py               ← NEW (database operations)
├── sap_service.py            ← NEW (SAP OData integration)
├── aws_s3.py                 ← NEW (S3 upload)
├── email_service.py          ← NEW (email notifications)
├── bts_processor.py          ← NEW (main orchestrator, 8-step flow)
├── bts_integration.py        ← NEW (integration hook)
├── bts_runner.py             ← NEW (standalone runner, if using Option 2)
├── .env                      ← Updated (added credentials)
├── requirements.txt          ← Updated (added dependencies)
└── INTEGRATION_GUIDE.md      ← This file
```

## Processing Flow

```
FTP Upload (existing)
    ↓
OCR Extraction via /extract API (existing)
    ↓
✨ NEW: BTS Processing ✨
    ├─ Step 1: Extract OCR data
    ├─ Step 2: Lookup vendor code (GST/PAN → lifnr)
    ├─ Step 3: Fetch vendor details from SAP
    ├─ Step 4: Check for PO contract (Entry Type: MM or FI)
    ├─ Step 5: Insert into invoice_entries (generate BTS_NO)
    ├─ Step 6: Insert/update in users table
    ├─ Step 7: Upload PDF to S3
    └─ Step 8: Send email notifications (if FI type)
    ↓
File moved to done/ (existing)
```

## Testing

### Test 1: Database Connection
```bash
python3 -c "
from database import Database
import config
db = Database(config.DB_CONNECTION_STRING)
print('✅ DB connected' if db.connection else '❌ DB failed')
"
```

### Test 2: SAP Vendor Lookup
```bash
python3 -c "
from sap_service import SAPService
import config
sap = SAPService(config.SAP_BASE_URL, config.SAP_USER, config.SAP_PASSWORD, config.SAP_CLIENT_ID)
code = sap.get_vendor_code(gst_number='27ABCDE1234F1Z5')
print(f'✅ Vendor: {code}' if code else '❌ Not found')
"
```

### Test 3: S3 Upload
```bash
python3 -c "
from aws_s3 import S3Service
import config
s3 = S3Service(config.AWS_ACCESS_KEY, config.AWS_SECRET_KEY, config.AWS_S3_BUCKET, config.AWS_S3_REGION)
url = s3.upload_file(b'test content', 'test/test.txt')
print(f'✅ Uploaded: {url}' if url else '❌ Upload failed')
"
```

### Test 4: Email Service
```bash
python3 -c "
from email_service import EmailService
import config
email = EmailService(config.SMTP_SERVER, config.SMTP_PORT, config.SMTP_USERNAME, config.SMTP_PASSWORD, config.SENDER_EMAIL)
html = EmailService.prepare_invoice_notification_html('1000000001', 'Test Vendor', 'INV-001', '2026-08-06', '100000')
print('✅ Email template prepared')
"
```

### Test 5: Full BTS Processing
```bash
python3 -c "
from bts_integration import process_with_bts

# Sample OCR data
sample_ocr = {
    'success': True,
    'fields': {
        'invoice_number': 'INV-TEST-001',
        'invoice_amount': '100000.00',
        'invoice_date': '2026-08-06',
        'vendor_name': 'Test Vendor',
        'vendor_gst': '27ABCDE1234F1Z5',
        'vendor_pan': 'AAATT5055K',
        'line_items': []
    }
}

# Note: Requires actual invoice file
# result = process_with_bts('/path/to/test.pdf', sample_ocr)
# print(result)
"
```

## Troubleshooting

### Database Connection Failed
- Check DB_HOST, DB_PORT, DB_USER, DB_PASSWORD in .env
- Verify ODBC driver installed: `odbcinst -q -l`
- Test connectivity: `sqlcmd -S 10.1.0.34 -U cwconborddev -P Cwcadmin@321`

### SAP Lookup Returns None
- Verify SAP credentials in .env
- Check if custom SAP services exist (vendorGSTSet, vendorPANSet, vendorDetailsSet)
- Fallback: Use local vendor table or manual mapping

### S3 Upload Fails
- Verify AWS_ACCESS_KEY and AWS_ACCESS_SECRET_KEY in .env
- Check S3 bucket exists and is accessible
- Verify IAM permissions: s3:PutObject on the bucket

### Email Not Sending
- Verify SMTP credentials in .env
- Check SendGrid API key is valid
- Verify SENDER_EMAIL is correct

## Next Steps

1. Choose integration approach (Option 1 or 2)
2. Install dependencies: `pip install -r requirements.txt`
3. Update .env with your credentials
4. Run tests to verify connectivity
5. Deploy and monitor logs

For questions or issues, refer to the main implementation document: `OCR_FTP_Fresh_Implementation.md`
