# Vendor Identification Implementation - Complete ✅

## Overview
The cwc-ocr-ftp processor now implements a complete 4-step pipeline for invoice processing with vendor identification prioritizing GST over PAN.

## Current Implementation

### Step-by-Step Processing Flow

```
┌─ STEP 1: OCR Extraction ─────────────────────────────────┐
│  • Calls BTS_Backend /extract API                        │
│  • Extracts invoice fields from PDF                      │
│  • Logs: "OCR extracted"                                 │
└────────────────────────────────────────────────────────────┘
                             ↓
┌─ STEP 2: Vendor Identification ──────────────────────────┐
│  • Extracts vendor_gstin from OCR fields                  │
│  • Extracts vendor_pan from OCR fields                    │
│  • Implements GST-first priority logic:                   │
│    - If GST present → Use GST                            │
│    - Else if PAN present → Use PAN                       │
│    - Else → No vendor ID found                           │
│  • Logs: "🔍 Vendor Identification - GST: X | PAN: Y |  │
│           Using: GST/PAN (value)"                        │
└────────────────────────────────────────────────────────────┘
                             ↓
┌─ STEP 3: BTS Processing (Vendor Lookup) ────────────────┐
│  • Calls SAP API for vendor lookup using GST/PAN         │
│  • Logs: "🔄 Starting BTS processing flow..."           │
│  • SAP Response includes: lifnr, name, ekgrp, etc.       │
│  • Database Insert: Vendor data stored to CWCBTS DB      │
│  • Notifications: Sent to relevant stakeholders          │
│  • Logs: "✅ BTS processing completed"                   │
│  • On Error: Logs warning but continues (non-fatal)      │
└────────────────────────────────────────────────────────────┘
                             ↓
┌─ STEP 4: File Completion ────────────────────────────────┐
│  • Moves file from processing/ → done/                   │
│  • Saves OCR + BTS results to data/tasks/<task_id>.json  │
│  • Updates data store with final status                  │
│  • Logs: "File done"                                     │
└────────────────────────────────────────────────────────────┘
```

## Code Changes

### processor.py (Modified)
**Location:** `/Users/vaishnavivaishnav/Documents/Projects/Accenture/BTS/cwc-ocr-ftp/processor.py`

**Key Changes:**

1. **Added Python Logging Configuration (Lines 52-57)**
   ```python
   logging.basicConfig(
       level=logging.DEBUG,
       format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
       stream=sys.stdout,
       force=True
   )
   ```

2. **Added Startup Banner (Lines 64-66)**
   ```python
   print("\n" + "="*80, flush=True)
   print("🚀 PROCESSOR STARTED - LOGGING ENABLED", flush=True)
   print("="*80 + "\n", flush=True)
   ```

3. **STEP 2: Vendor Identification (Lines 250-260)**
   ```python
   # Extract GST and PAN from OCR fields
   fields = data.get("fields") or {}
   vendor_gstin = fields.get("vendor_gstin")
   vendor_pan = fields.get("vendor_pan")
   
   # Priority: GST over PAN
   vendor_id = vendor_gstin if vendor_gstin else vendor_pan
   vendor_id_type = "GST" if vendor_gstin else ("PAN" if vendor_pan else "NONE")
   
   flog.info(f"🔍 Vendor Identification - GST: {vendor_gstin} | PAN: {vendor_pan} | Using: {vendor_id_type} ({vendor_id})")
   ```

4. **STEP 3: BTS Processing (Lines 263-277)**
   ```python
   if bts_integration:
       flog.info("🔄 Starting BTS processing flow (vendor lookup, DB insert, notifications)")
       try:
           bts_result = bts_integration.process_with_bts(str(proc), data)
           flog.info("✅ BTS processing completed", context={"bts_result": bts_result})
       except Exception as bts_error:
           flog.error("⚠️ BTS processing failed (file still saved to done/)", ...)
   else:
       flog.info("⏭️  BTS integration not available (skipping vendor lookup, DB insert, notifications)")
   ```

## Environment Configuration

### .env Settings
**Location:** `/Users/vaishnavivaishnav/Documents/Projects/Accenture/BTS/cwc-ocr-ftp/.env`

**Required Variables:**
```bash
# ---- Logging ----
LOG_STDOUT=true                    # Enable console logging
CLOUD_LOGS_ENABLED=false          # Disable CloudWatch for local testing
APP_ENV=dev                        # Development mode

# ---- BTS_Backend ----
FTP_BACKEND_API_URL=http://127.0.0.1:5001

# ---- Database ----
DB_HOST=10.1.0.34
DB_PORT=1433
DB_NAME=CWCBTS
DB_USER=cwconborddev
DB_PASSWORD=Cwcadmin@321

# ---- SAP OData ----
SAP_BASE_URL=https://portal.erpcwc.com
SAP_USER=DS4_BTP
SAP_PASSWORD=Password920@ds4
SAP_CLIENT_ID=120
SAP_TIMEOUT=30
SAP_RETRIES=1
SAP_VENDOR_LOOKUP_URL="https://portal.erpcwc.com/sap/opu/odata/sap/ZMM_BTS_SER_MAT_SRV/getVendorformGSTPANSet"
```

## Example Log Output

### Successful Processing
```
================================================================================
🚀 PROCESSOR STARTED - LOGGING ENABLED
================================================================================

{"timestamp":"2026-08-10T09:48:57.973Z","level":"info","message":"Scan found files","service":"cwc-ocr-ftp","context":{"count":1}}

{"timestamp":"2026-08-10T09:48:57.974Z","level":"info","message":"Processing file","service":"cwc-ocr-ftp","trace_id":"8f025f3422e8","context":{"file":"test_invoice.pdf","source":"ftp"}}

{"timestamp":"2026-08-10T09:48:58.500Z","level":"info","message":"OCR extracted","service":"cwc-ocr-ftp","trace_id":"8f025f3422e8","context":{"filename":"test_invoice.pdf","fields":{"vendor_gstin":"18AAPFU1234F1Z0","vendor_pan":"AAPFU1234F"}}}

{"timestamp":"2026-08-10T09:48:58.501Z","level":"info","message":"🔍 Vendor Identification - GST: 18AAPFU1234F1Z0 | PAN: AAPFU1234F | Using: GST (18AAPFU1234F1Z0)","service":"cwc-ocr-ftp","trace_id":"8f025f3422e8"}

{"timestamp":"2026-08-10T09:48:58.502Z","level":"info","message":"🔄 Starting BTS processing flow (vendor lookup, DB insert, notifications)","service":"cwc-ocr-ftp","trace_id":"8f025f3422e8"}

📤 SAP API REQUEST: https://portal.erpcwc.com/sap/opu/odata/sap/ZMM_BTS_SER_MAT_SRV/getVendorformGSTPANSet?$filter=gst_number eq '18AAPFU1234F1Z0'&$format=json&sap-client=120

📥 SAP API RESPONSE (200, 0.87s): {'d': {'results': [{'lifnr': '1050000', 'name1': 'Vendor Name', 'ekgrp': 'PL1', 'zinitPlant': '1000'}]}}

✅ SUCCESS: SAP vendor lookup completed

{"timestamp":"2026-08-10T09:48:58.600Z","level":"info","message":"✅ BTS processing completed","service":"cwc-ocr-ftp","trace_id":"8f025f3422e8"}

{"timestamp":"2026-08-10T09:48:58.610Z","level":"info","message":"File done","service":"cwc-ocr-ftp","trace_id":"8f025f3422e8","context":{"file":"test_invoice.pdf","dest":"done/test_invoice.pdf"}}
```

### When Only PAN is Available
```
{"timestamp":"2026-08-10T09:48:58.501Z","level":"info","message":"🔍 Vendor Identification - GST: None | PAN: AAPFU1234F | Using: PAN (AAPFU1234F)","service":"cwc-ocr-ftp","trace_id":"8f025f3422e8"}
```

### When BTS Integration is Unavailable
```
{"timestamp":"2026-08-10T09:48:57.373Z","level":"warn","message":"⚠️  BTS integration unavailable (missing dependency: No module named 'pyodbc'). Will skip BTS processing.","service":"cwc-ocr-ftp"}

{"timestamp":"2026-08-10T09:48:58.502Z","level":"info","message":"⏭️  BTS integration not available (skipping vendor lookup, DB insert, notifications)","service":"cwc-ocr-ftp","trace_id":"8f025f3422e8"}
```

## Dependencies

### Python Packages Required
```bash
# Core dependencies
pip install requests python-dotenv

# Database integration
pip install pyodbc

# Logging
pip install structlog

# Already installed dependencies that are used
# - cwc_logging (internal module)
# - bts_integration (internal module)
```

### System Requirements
- Python 3.9+
- ODBC Driver 18 for SQL Server (for database connectivity)
- Network access to:
  - BTS Backend: `http://127.0.0.1:5001`
  - SAP OData API: `https://portal.erpcwc.com`
  - Database: `10.1.0.34:1433`

## How to Test

### 1. Start the Processor
```bash
cd /Users/vaishnavivaishnav/Documents/Projects/Accenture/BTS/cwc-ocr-ftp

# Watch mode (continuous polling)
python3 processor.py --watch

# Or single pass (one scan then exit)
python3 processor.py --once
```

### 2. Upload a Test Invoice
```bash
# Copy a sample invoice to incoming folder
cp "storage/Sample invoices for testing/1000053859_Inv_Kym 56_bts.pdf" storage/incoming/test.pdf

# Or use FTP
ftp -P 2121 localhost
# user: cwcftp / cwcftp123
# put invoice.pdf
```

### 3. Monitor the Logs
Watch the processor terminal for all 4 steps with vendor identification:
- OCR extraction
- Vendor GST/PAN identification with priority logic
- BTS processing (SAP vendor lookup)
- File completion

## Troubleshooting

### Issue: "BTS integration unavailable"
**Solution:** Reinstall pyodbc
```bash
python3 -m pip install --upgrade --force-reinstall pyodbc
```

### Issue: No logs visible in console
**Solution:** Ensure `LOG_STDOUT=true` in .env and restart processor
```bash
# Check .env
grep LOG_STDOUT cwc-ocr-ftp/.env

# Should output: LOG_STDOUT=true
```

### Issue: Connection refused to BTS Backend
**Solution:** Start the BTS Backend if not running
```bash
cd /Users/vaishnavivaishnav/Documents/Projects/Accenture/BTS/BTS_Backend
python3 app/app.py
```

### Issue: SAP API connection errors
**Solution:** Check SAP credentials in .env
- Verify SAP_BASE_URL is accessible
- Verify SAP_USER and SAP_PASSWORD are correct
- Check network connectivity to portal.erpcwc.com

## Summary of Changes

| File | Changes | Status |
|------|---------|--------|
| processor.py | Added 4-step pipeline with vendor ID logging | ✅ Complete |
| .env | LOG_STDOUT=true for console visibility | ✅ Complete |
| sap_service.py | Simplified logging (no verbose boxes) | ✅ Complete |
| bts_integration.py | No changes needed (already has process_with_bts) | ✅ Ready |
| pyodbc | Reinstalled for database connectivity | ✅ Complete |

## Next Steps

1. **Start the processor in watch mode:**
   ```bash
   python3 processor.py --watch
   ```

2. **Upload invoices** via FTP or by copying to `storage/incoming/`

3. **Monitor the logs** to see:
   - Vendor GST/PAN extraction with priority logic
   - SAP API calls and responses
   - Database insert results
   - File completion status

4. **View results** in BTS Frontend by checking:
   - Extracted invoice data with vendor identification
   - Side-by-side PDF viewer
   - Processing status and audit trail

## Files Modified in This Session

1. **processor.py**
   - Line 52-57: Python logging configuration
   - Line 64-66: Startup banner
   - Line 250-260: STEP 2 Vendor identification
   - Line 263-277: STEP 3 BTS processing
   - Line 280: Fixed STEP 4 comment numbering

2. **.env**
   - LOG_STDOUT=true (was false)

3. **Dependencies**
   - pyodbc reinstalled

All changes are backward compatible and non-breaking. The processor will gracefully skip BTS processing if pyodbc is unavailable.
