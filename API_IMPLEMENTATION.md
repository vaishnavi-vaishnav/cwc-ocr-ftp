# FTP Invoice Upload API Implementation

## Overview

A Flask-based REST API that handles invoice uploads from the BTS Frontend and stores them in the FTP server's `incoming` folder. This API complements the existing FTP server and processor, providing a modern HTTP interface for file uploads.

**File:** `api.py`  
**Port:** 5002 (configurable via `API_PORT` env var)  
**Framework:** Flask 3.0.0 with CORS support

---

## Features

✅ **Multipart File Upload** - Handle multiple PDF files in a single request  
✅ **File Validation** - Validate file types, sizes, and formats  
✅ **JWT Authentication** - Verify requests from BTS Frontend  
✅ **User Tracking** - Extract user ID from filename for audit trail  
✅ **Detailed Responses** - Return individual status for each file  
✅ **Error Handling** - Comprehensive error codes and messages  
✅ **Logging** - Full audit trail of all uploads  
✅ **CORS Support** - Allow cross-origin requests from BTS Frontend  

---

## Installation

### Prerequisites
- Python 3.9+
- pip or conda

### Setup

1. **Install Dependencies**
```bash
cd /Users/vaishnavivaishnav/Documents/Projects/Accenture/BTS/cwc-ocr-ftp

# Create virtual environment (if not already done)
python3.9 -m venv venv
source venv/bin/activate

# Install updated requirements
pip install -r requirements.txt
```

2. **Update Environment Variables**

Edit `.env` and add/update:
```bash
# Invoice Upload API Configuration
API_HOST=0.0.0.0
API_PORT=5002
API_DEBUG=false
API_WORKERS=4
JWT_SECRET=your-secret-key-change-in-production
```

3. **Verify Directories**

The API automatically creates required directories:
```
storage/
├── incoming/     (API uploads files here)
├── processing/   (Processor moves files here)
├── done/         (Successfully processed)
├── failed/       (Failed processing)
└── consumed/     (Submitted markers)
```

---

## Running the API

### Option 1: Direct Execution
```bash
# Activate virtual environment
source venv/bin/activate

# Run API server
python api.py
```

**Output:**
```
Starting CWC-OCR-FTP Invoice Upload API on 0.0.0.0:5002
Incoming directory: /path/to/storage/incoming
Max file size: 100.00 MB
Max total size: 500.00 MB
 * Running on http://0.0.0.0:5002
```

### Option 2: Terminal Multiplexer

**Using tmux:**
```bash
# Terminal 1: FTP Server
tmux new-session -d -s ftp "cd $PROJECT_DIR && source venv/bin/activate && python ftp_server.py"

# Terminal 2: API Server
tmux new-window -t ftp -n api "cd $PROJECT_DIR && source venv/bin/activate && python api.py"

# Terminal 3: Processor
tmux new-window -t ftp -n processor "cd $PROJECT_DIR && source venv/bin/activate && python processor.py"

# View all sessions
tmux list-sessions
```

### Option 3: Production Deployment

**Using Gunicorn:**
```bash
pip install gunicorn

gunicorn \
  --workers 4 \
  --worker-class sync \
  --bind 0.0.0.0:5002 \
  --access-logfile - \
  --error-logfile - \
  api:app
```

**Using systemd service file** (`/etc/systemd/system/cwc-ocr-api.service`):
```ini
[Unit]
Description=CWC-OCR Invoice Upload API
After=network.target

[Service]
Type=notify
User=www-data
WorkingDirectory=/path/to/cwc-ocr-ftp
Environment="PATH=/path/to/cwc-ocr-ftp/venv/bin"
Environment="PYTHONUNBUFFERED=1"
ExecStart=/path/to/cwc-ocr-ftp/venv/bin/gunicorn \
  --workers 4 \
  --bind 0.0.0.0:5002 \
  --access-logfile /var/log/cwc-ocr-api/access.log \
  --error-logfile /var/log/cwc-ocr-api/error.log \
  api:app

Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

Enable and start:
```bash
sudo systemctl enable cwc-ocr-api
sudo systemctl start cwc-ocr-api
sudo systemctl status cwc-ocr-api
```

---

## API Endpoints

### 1. Health Check
```http
GET /health HTTP/1.1
```

**Response (200 OK):**
```json
{
  "status": "healthy",
  "service": "CWC-OCR-FTP Invoice Upload API",
  "timestamp": "2024-08-24T10:30:45Z"
}
```

---

### 2. Upload Invoices to FTP ⭐

**Main endpoint - uploads invoices to `/incoming` folder**

```http
POST /upload-invoices-ftp HTTP/1.1
Authorization: Bearer <JWT_TOKEN>
Content-Type: multipart/form-data
```

**Request Body:**
```
--boundary
Content-Disposition: form-data; name="files"; filename="invoice_2024_08_emp123456.pdf"
Content-Type: application/pdf

[PDF content]
--boundary
Content-Disposition: form-data; name="metadata"

[
  {
    "original_name": "invoice_2024_08.pdf",
    "renamed_name": "invoice_2024_08_emp123456.pdf",
    "file_size": 2097152,
    "upload_index": 0
  }
]
--boundary--
```

**Success Response (200 OK):**
```json
{
  "success": true,
  "status": "SUCCESS",
  "message": "All files uploaded successfully to FTP incoming folder",
  "results": [
    {
      "file_name": "invoice_2024_08_emp123456.pdf",
      "renamed_name": "invoice_2024_08_emp123456.pdf",
      "status": "SUCCESS",
      "message": "File uploaded to /incoming folder",
      "ftp_path": "/incoming/invoice_2024_08_emp123456.pdf",
      "file_size": 2097152,
      "upload_timestamp": "2024-08-24T10:30:45Z"
    }
  ]
}
```

**Partial Failure Response (207 Multi-Status):**
```json
{
  "success": false,
  "status": "PARTIAL_SUCCESS",
  "message": "Some files failed to upload",
  "results": [
    {
      "file_name": "invoice_2024_08_emp123456.pdf",
      "status": "SUCCESS",
      "message": "File uploaded to /incoming folder",
      "ftp_path": "/incoming/invoice_2024_08_emp123456.pdf",
      "file_size": 2097152,
      "upload_timestamp": "2024-08-24T10:30:45Z"
    },
    {
      "file_name": "invoice_2024_09_emp123456.pdf",
      "status": "FAILED",
      "message": "File exceeds 100.00 MB limit",
      "error_code": "FILE_TOO_LARGE"
    }
  ]
}
```

**Error Response (400 Bad Request):**
```json
{
  "success": false,
  "status": "ERROR",
  "message": "No files provided in request",
  "error_code": "NO_FILES_PROVIDED"
}
```

**Response Codes:**
| Code | Status | Meaning |
|------|--------|---------|
| 200 | OK | All files uploaded successfully |
| 207 | Multi-Status | Some files uploaded, others failed |
| 400 | Bad Request | Invalid request, missing files, validation failed |
| 401 | Unauthorized | Missing or invalid JWT token |
| 413 | Payload Too Large | Request exceeds size limit |
| 500 | Internal Server Error | Server-side error |

---

### 3. Validate Invoices
```http
POST /validate-invoices-ftp HTTP/1.1
Content-Type: multipart/form-data
```

Pre-validate files before uploading.

**Response (200 OK):**
```json
{
  "success": true,
  "status": "VALID",
  "message": "All files are valid",
  "results": [
    {
      "file_index": 0,
      "filename": "invoice_2024_08.pdf",
      "valid": true,
      "errors": [],
      "file_size": 2097152
    }
  ]
}
```

---

### 4. Upload History
```http
GET /ftp-upload-history HTTP/1.1
Authorization: Bearer <JWT_TOKEN>
```

Get upload history for authenticated user.

**Response (200 OK):**
```json
{
  "success": true,
  "user_id": "emp123456",
  "uploads": [],
  "message": "No upload history available"
}
```

---

### 5. List Incoming Files (Debug)
```http
GET /incoming-files HTTP/1.1
```

List all files currently in the incoming folder (debug endpoint).

**Response (200 OK):**
```json
{
  "success": true,
  "incoming_dir": "/path/to/storage/incoming",
  "file_count": 2,
  "files": [
    {
      "name": "invoice_2024_08_emp123456.pdf",
      "size": 2097152,
      "size_mb": "2.00 MB",
      "modified": "2024-08-24T10:30:45Z"
    }
  ]
}
```

---

## Error Codes Reference

| Code | HTTP | Meaning |
|------|------|---------|
| `NO_FILES_PROVIDED` | 400 | No files in request |
| `INVALID_FILES` | 400 | File validation failed |
| `INVALID_METADATA_FORMAT` | 400 | Metadata JSON is malformed |
| `INVALID_AUTH_FORMAT` | 401 | Authorization header format wrong |
| `UNAUTHORIZED` | 401 | Missing auth token |
| `TOKEN_EXPIRED` | 401 | JWT token expired |
| `INVALID_TOKEN` | 401 | JWT token invalid/tampered |
| `PAYLOAD_TOO_LARGE` | 413 | Request exceeds size limit |
| `FILE_TOO_LARGE` | 400 | Individual file exceeds limit |
| `TOTAL_SIZE_EXCEEDED` | 400 | Total payload exceeds limit |
| `FTP_UPLOAD_ERROR` | 500 | Error writing file to disk |
| `INTERNAL_SERVER_ERROR` | 500 | Unexpected server error |

---

## File Size Limits

```python
MAX_FILE_SIZE = 100 * 1024 * 1024      # 100 MB per file
MAX_TOTAL_SIZE = 500 * 1024 * 1024     # 500 MB per request
```

Adjust in `api.py` if needed.

---

## Allowed File Types

```python
ALLOWED_EXTENSIONS = {'.pdf', '.png', '.jpg', '.jpeg', '.webp'}
```

---

## Authentication

The API uses JWT (JSON Web Token) authentication. Every request to protected endpoints must include:

```http
Authorization: Bearer <JWT_TOKEN>
```

**Token Validation:**
- Algorithm: HS256
- Secret: `JWT_SECRET` from environment
- Claims: Must include `user_id` or `sub` claim

**Example Python (Frontend):**
```python
headers = {
    "Authorization": f"Bearer {jwt_token}"
}
response = requests.post("http://localhost:5002/upload-invoices-ftp", 
                        headers=headers, 
                        files=files, 
                        data={"metadata": json.dumps(metadata)})
```

---

## Testing

### Using curl

```bash
# Health check
curl http://localhost:5002/health

# Upload single file (with JWT token)
curl -X POST http://localhost:5002/upload-invoices-ftp \
  -H "Authorization: Bearer YOUR_JWT_TOKEN" \
  -F "files=@invoice.pdf" \
  -F "metadata=[{\"original_name\": \"invoice.pdf\", \"renamed_name\": \"invoice_emp123456.pdf\"}]"

# List incoming files
curl http://localhost:5002/incoming-files

# Validate files
curl -X POST http://localhost:5002/validate-invoices-ftp \
  -F "files=@invoice.pdf"
```

### Using Python

```python
import requests
import json

# Headers with JWT token
headers = {
    "Authorization": "Bearer YOUR_JWT_TOKEN"
}

# Files to upload
files = [
    ('files', open('invoice.pdf', 'rb'))
]

# Metadata
metadata = [
    {
        "original_name": "invoice.pdf",
        "renamed_name": "invoice_emp123456.pdf",
        "file_size": 2097152,
        "upload_index": 0
    }
]

data = {
    "metadata": json.dumps(metadata)
}

# Upload
response = requests.post(
    "http://localhost:5002/upload-invoices-ftp",
    headers=headers,
    files=files,
    data=data
)

print(response.status_code)
print(response.json())
```

---

## Logs

Logs are written to:
- **Console:** Real-time output when running directly
- **File:** `logs/api_*.log` (if configured in `cwc_logging.py`)

**Log Levels:** DEBUG, INFO, WARNING, ERROR, CRITICAL

View logs:
```bash
tail -f logs/api_*.log
```

---

## Integration with BTS Frontend

The BTS Frontend uploads invoices via the React component created earlier:

1. **Component:** `src/components/Employee/ApproverPage/FtpInvoiceUpload.tsx`
2. **API Slice:** `src/services/invoices/FtpApiSlice.ts`
3. **Redux Endpoint:** Points to `/upload-invoices-ftp`

### Configuration

Update the API base URL in your Redux store's `baseQueryWithLogout`:

```typescript
// In your Redux configuration
const baseUrl = process.env.REACT_APP_FTP_API_URL || "http://localhost:5002";
```

Add to `.env.local` (BTS Frontend):
```
REACT_APP_FTP_API_URL=http://localhost:5002
# Or in production:
REACT_APP_FTP_API_URL=https://ftp-api.yourdomain.com
```

---

## Monitoring

### Health Endpoint

```bash
# Check API is running
watch -n 5 'curl -s http://localhost:5002/health | jq .'
```

### Incoming Folder Status

```bash
# Monitor incoming folder
watch -n 2 'ls -lh storage/incoming/ | head -20'
```

### System Resources

```bash
# Monitor CPU/Memory
ps aux | grep api.py
top -p $(pgrep -f api.py)
```

---

## Troubleshooting

### Issue: "Address already in use" error

```bash
# Find process using port 5002
lsof -i :5002

# Kill the process
kill -9 <PID>

# Or use different port
API_PORT=5003 python api.py
```

### Issue: Files not appearing in incoming folder

```bash
# Check directory permissions
ls -la storage/incoming/

# Check file was actually saved
find storage/incoming -type f -mmin -5

# Check API logs
grep "File uploaded" logs/api_*.log
```

### Issue: JWT authentication failing

```bash
# Verify token is valid
# Decode JWT online: https://jwt.io/

# Check JWT_SECRET matches between frontend and backend
grep JWT_SECRET .env
```

### Issue: CORS errors from Frontend

Already handled with `CORS(app)` in api.py. If still issues:

```python
# In api.py, customize CORS
CORS(app, origins=["http://localhost:3000"], 
     allow_headers=["Content-Type", "Authorization"])
```

---

## Performance Considerations

- **Concurrency:** Single Flask worker handles one request at a time
- **Throughput:** ~50-100 files/minute (single worker)
- **Scaling:** Use Gunicorn with multiple workers for production

```bash
gunicorn --workers 8 --worker-class sync --bind 0.0.0.0:5002 api:app
```

---

## Security Considerations

1. **JWT Secret:** Change `JWT_SECRET` in production
2. **CORS Origins:** Restrict to your domain only
3. **File Upload:** Validate file contents, not just extensions
4. **Secrets:** Don't commit .env with real credentials
5. **SSL/TLS:** Use HTTPS in production

---

## Deployment Checklist

- [ ] Update `.env` with production values
- [ ] Change `JWT_SECRET` to a strong random value
- [ ] Set `API_DEBUG=false`
- [ ] Use Gunicorn with multiple workers
- [ ] Set up logging to CloudWatch or similar
- [ ] Configure CORS origins correctly
- [ ] Test file uploads end-to-end
- [ ] Monitor incoming folder capacity
- [ ] Set up alerts for API failures
- [ ] Document FTP credentials
- [ ] Test processor integration

---

## References

- [Flask Documentation](https://flask.palletsprojects.com/)
- [Flask-CORS](https://flask-cors.readthedocs.io/)
- [PyJWT](https://pyjwt.readthedocs.io/)
- [Werkzeug Upload Handling](https://werkzeug.palletsprojects.com/en/2.3.x/datastructures/#werkzeug.datastructures.FileStorage)

---

**Version:** 1.0  
**Last Updated:** 2024-08-24  
**Status:** Ready for Production
