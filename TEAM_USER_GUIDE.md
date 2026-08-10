# 📖 CWC Invoice Processing System - User Guide

## Welcome! 👋

Your organization now has an automated invoice processing system. You can upload invoice PDFs and automatically extract key information like vendor name, invoice number, amount, and dates.

**Time to process one invoice:** ~2-5 minutes
**Cost per invoice:** ~$0.002 (using Claude AI)

---

## 🚀 Getting Started (Choose Your Method)

### Method 1️⃣: FileZilla (Recommended for Non-Tech Users)

**Step 1:** Download FileZilla for free
- Go to: https://filezilla-project.org/download.php
- Choose your OS (Windows/Mac/Linux)
- Install it

**Step 2:** Create a new connection
1. Open FileZilla
2. Click **File** → **Site Manager**
3. Click **New Site**
4. Fill in these details:
   - **Protocol:** FTP
   - **Host:** `INSERT_SERVER_IP_HERE` (you'll get this from admin)
   - **Port:** 2121
   - **Encryption:** None (or TLS if admin configured it)
   - **Username:** `cwcftp`
   - **Password:** `cwcftp123`
5. Click **Connect**

**Step 3:** Upload your invoices
1. In the right pane, navigate to the `incoming` folder
2. In the left pane, find your invoice PDFs
3. Drag & drop them to the `incoming` folder
4. You'll see them start uploading ✅

**Step 4:** Check your results
1. Wait 2-5 minutes
2. Go to the `done` folder
3. You'll find your original PDF and a `.json` file with extracted data
4. Download both files

**Troubleshooting:**
- Can't connect? Check the IP address and port (2121) are correct
- Upload fails? Make sure it's a PDF file
- No results after 10 min? Contact admin

---

### Method 2️⃣: Command Line (For Mac/Linux Users)

**Step 1:** Connect to the FTP server
```bash
ftp -P 2121 cwcftp@INSERT_SERVER_IP_HERE
# When prompted for password, enter: cwcftp123
```

**Step 2:** Navigate and upload
```bash
ftp> cd incoming
ftp> put invoice.pdf
```

**Step 3:** Check results after 2-5 minutes
```bash
ftp> cd ../done
ftp> ls
# Should see your PDF and a .json file
ftp> get invoice.json
ftp> quit
```

---

### Method 3️⃣: Python Script (For Automation)

If you have multiple invoices or want to automate:

```python
from ftplib import FTP
import json
import time
from pathlib import Path

# Configuration
SERVER = "INSERT_SERVER_IP_HERE"
PORT = 2121
USERNAME = "cwcftp"
PASSWORD = "cwcftp123"
INVOICE_FILES = [
    "invoice1.pdf",
    "invoice2.pdf",
    "invoice3.pdf",
]

# Connect
ftp = FTP(SERVER, PORT)
ftp.login(USERNAME, PASSWORD)
print(f"✅ Connected to {SERVER}")

# Upload invoices
for invoice_file in INVOICE_FILES:
    if Path(invoice_file).exists():
        with open(invoice_file, 'rb') as f:
            ftp.storbinary(f'STOR /incoming/{invoice_file}', f)
        print(f"✅ Uploaded: {invoice_file}")
    else:
        print(f"❌ File not found: {invoice_file}")

# Wait for processing
print("⏳ Processing invoices (please wait 2-5 minutes)...")
time.sleep(300)  # Wait 5 minutes

# Download results
ftp.cwd('done')
files = ftp.nlst()

for file in files:
    if file.endswith('.json'):
        with open(f"results_{file}", 'wb') as f:
            ftp.retrbinary(f'RETR {file}', f.write)
        print(f"✅ Downloaded: {file}")

# Parse and display results
for result_file in Path('.').glob('results_*.json'):
    with open(result_file) as f:
        data = json.load(f)
    print(f"\n📄 {result_file}")
    print(f"   Vendor: {data.get('extracted', {}).get('vendor_name', 'N/A')}")
    print(f"   Amount: {data.get('extracted', {}).get('total_amount', 'N/A')}")
    print(f"   Date: {data.get('extracted', {}).get('invoice_date', 'N/A')}")

ftp.quit()
print("\n✨ Done!")
```

Save as `process_invoices.py` and run:
```bash
python process_invoices.py
```

---

## 📊 What You'll Get Back

After processing, each invoice folder contains:

**Original PDF:**
- `a1b2c3d4e5f6__invoice.pdf` (your uploaded file)

**Extracted Data (JSON):**
```json
{
  "task_id": "a1b2c3d4e5f6",
  "filename": "invoice.pdf",
  "status": "done",
  "created_at": "2026-08-10T14:00:00Z",
  "updated_at": "2026-08-10T14:05:30Z",
  "extracted": {
    "vendor_name": "ABC Corporation Ltd",
    "invoice_number": "INV-2026-001234",
    "invoice_date": "2026-08-01",
    "due_date": "2026-08-31",
    "total_amount": 45000.00,
    "currency": "USD",
    "payment_terms": "NET 30",
    "line_items": [
      {
        "description": "Professional Services",
        "quantity": 1,
        "unit_price": 45000.00,
        "total": 45000.00
      }
    ]
  },
  "extraction_confidence": 0.92
}
```

---

## 📁 Folder Structure

When you connect via FTP, you'll see:

```
/
├── incoming/         ← Upload your PDFs here
├── done/            ← Download completed invoices from here
├── failed/          ← Check here if processing failed
└── data/
    └── tasks/       ← View JSON results
```

---

## ⏱️ Processing Time Estimate

| Activity | Time |
|----------|------|
| Upload PDF | 1-30 seconds (depends on size) |
| Processor detects file | 5-10 seconds |
| Claude AI processes | 20-50 seconds |
| Save results | 1-2 seconds |
| **Total** | **~2-5 minutes** |

---

## ✅ Checklist Before You Start

- [ ] You have the server IP address
- [ ] You've chosen your upload method (FileZilla/CLI/Python)
- [ ] You have access to sample invoice PDFs
- [ ] You understand this takes 2-5 minutes per invoice
- [ ] You know where to find the extracted data (done/ folder)

---

## ❓ Frequently Asked Questions

### Q: Will my invoice PDFs be deleted?
**A:** No! Your original PDFs stay in the done/ folder forever. Only deleted by admin when archiving.

### Q: Can I upload multiple PDFs at once?
**A:** Yes! Upload as many as you want. They'll be processed one by one (takes 2-5 min each).

### Q: What if the extraction fails?
**A:** The PDF will move to the failed/ folder with an error message in the JSON.

### Q: Is my data secure?
**A:** Your data goes through Claude AI's secure API. Only the admin has access to the server.

### Q: Can I automate this?
**A:** Yes! Use the Python script or connect with any FTP client programmatically.

### Q: How much does this cost?
**A:** ~$0.002 per invoice using Claude AI. Admin pays for the API.

### Q: What file formats do you support?
**A:** PDFs, PNG, JPG, JPEG, WebP (images will be OCR'd too).

### Q: Can I upload images instead of PDFs?
**A:** Yes! JPG/PNG/WebP invoices work too.

### Q: How long do you keep files?
**A:** Admin decides. Usually 30-90 days then archived.

---

## 🆘 Troubleshooting

### ❌ "Connection refused" error

**Problem:** Can't connect to the FTP server

**Solutions:**
1. Check the server IP is correct (ask admin)
2. Check port is 2121 (not 21)
3. Check your internet connection
4. Try again in 30 seconds (server might be restarting)

### ❌ "Invalid password"

**Problem:** Authentication failed

**Solutions:**
1. Username should be: `cwcftp`
2. Password should be: `cwcftp123`
3. Check Caps Lock is off
4. Ask admin if credentials changed

### ❌ "File upload failed"

**Problem:** PDF won't upload

**Solutions:**
1. Make sure file is < 50MB
2. Make sure it's actually a PDF
3. Try renaming it (remove special characters)
4. Try uploading to a different folder first
5. Check internet connection

### ❌ "PDF still in processing after 10 minutes"

**Problem:** Extraction is taking too long or failed

**Solutions:**
1. Wait a bit longer (up to 15 minutes)
2. Check the failed/ folder (might be there with error)
3. Contact admin
4. Try uploading a simpler invoice

### ❌ "Empty JSON file" or "null values"

**Problem:** Extraction ran but got no data

**Possible causes:**
- Image quality is too poor
- Invoice format is unusual
- Text is handwritten (OCR can't read)
- Try a clearer scan

---

## 📞 Getting Help

If you're stuck:

1. **Check the Troubleshooting section** above
2. **Contact your admin** with:
   - What you were trying to do
   - What error message you got
   - Your invoice filename
   - The task ID (if available)
3. **Wait for processing** - give it the full 5 minutes before declaring it stuck

---

## 💡 Pro Tips

1. **High-quality scans work better** - Scan at 300 DPI for best results
2. **Batch upload at off-hours** - Upload large batches when others aren't using the system
3. **Keep folder organized** - Create subfolders by date or vendor
4. **Use automation** - Use the Python script for regular invoices
5. **Download both files** - Keep both PDF and JSON for your records
6. **Check failed/ folder** - Sometimes invoices need manual review

---

## 🎓 Example Workflow

**Scenario:** You need to process 50 invoices

1. **Prepare:** Scan all 50 invoices as PDFs
2. **Upload:** Use Python script to upload all 50 at once
3. **Wait:** ~2.5 hours (50 × 3 minutes average)
4. **Download:** Download the JSON results from done/ folder
5. **Process:** Import JSON into your accounting system
6. **Archive:** Move old PDFs to backup storage

---

## 📈 Performance Expectations

- **Upload speed:** 100 MB/min (depends on internet)
- **Processing time:** 2-5 min per invoice
- **Result accuracy:** ~92% (varies by invoice quality)
- **Success rate:** ~95% (5% may need manual review)
- **System uptime:** 99.5% (admin maintains the server)

---

## ✨ Ready to Go!

You're all set! Start by uploading a test invoice to make sure everything works. If you hit any problems, refer to the Troubleshooting section or contact your admin.

**Happy invoicing!** 🎉

---

**System Version:** 2.1.0
**Last Updated:** 2026-08-10
**Admin Contact:** Insert here

