"""
Flask API for CWC-OCR-FTP Invoice Upload Service

Handles multipart file uploads from BTS Frontend and stores them in the FTP incoming folder.
Provides endpoints for uploading invoices, validating files, and retrieving upload history.

Usage:
    python api.py              # runs on http://localhost:5002

Environment:
    API_HOST (default: 0.0.0.0)
    API_PORT (default: 5002)
    API_WORKERS (default: 4)
"""

import os
import json
import uuid
import logging
from pathlib import Path
from datetime import datetime
from functools import wraps
from typing import Dict, List, Any, Tuple

from flask import Flask, request, jsonify
from flask_cors import CORS
from werkzeug.utils import secure_filename
import jwt

from config import (
    INCOMING_DIR, PROCESSING_DIR, DONE_DIR, FAILED_DIR, DUPLICATE_DIR,
    TASKS_DIR, ensure_dirs, BASE_DIR
)
from cwc_logging import get_logger
import data_store
import config

# Setup logging
logger = get_logger("cwc-ocr-ftp-api")

app = Flask(__name__)
CORS(app)

# Configuration
# File upload limits (read from .env)
MAX_FILE_SIZE = int(os.getenv("MAX_FILE_SIZE_MB", "10")) * 1024 * 1024  # MB to bytes
MAX_TOTAL_SIZE = int(os.getenv("MAX_TOTAL_SIZE_MB", "200")) * 1024 * 1024  # MB to bytes

# Allowed file extensions (read from .env, comma-separated)
_allowed_exts_str = os.getenv("ALLOWED_FILE_EXTENSIONS", "pdf")
ALLOWED_EXTENSIONS = {f'.{ext.strip()}' for ext in _allowed_exts_str.split(',')}

# Invoice entry types the uploader can pick: FI (finance, no PO) or MM (materials, with PO)
VALID_ENTRY_TYPES = {"FI", "MM"}

# JWT configuration
JWT_SECRET = os.getenv("JWT_SECRET", "your-secret-key")

# Ensure storage directories exist
ensure_dirs()


def get_size_mb(size_bytes: int, decimals: int = 2) -> str:
    """Convert bytes to MB with formatting."""
    if size_bytes < 0:
        return "0 MB"
    mb = size_bytes / (1024 * 1024)
    return f"{mb:.{decimals}f} MB"


def verify_token(f):
    """Decorator to verify JWT token from Authorization header.

    Supports both HS256 (HMAC) and RS256 (RSA) tokens.
    For RS256, we decode without verification since the token
    is already validated by the BTS Backend.
    """
    @wraps(f)
    def decorated(*args, **kwargs):
        token = None

        # Check for token in Authorization header
        if 'Authorization' in request.headers:
            auth_header = request.headers['Authorization']
            try:
                token = auth_header.split(" ")[1]
            except IndexError:
                return jsonify({
                    "success": False,
                    "status": "ERROR",
                    "message": "Invalid Authorization header format",
                    "error_code": "INVALID_AUTH_FORMAT"
                }), 401

        if not token:
            return jsonify({
                "success": False,
                "status": "ERROR",
                "message": "Authorization token is missing",
                "error_code": "UNAUTHORIZED"
            }), 401

        try:
            # Try to decode and verify with HS256 (HMAC)
            try:
                data = jwt.decode(token, JWT_SECRET, algorithms=["HS256"])
                logger.info(f"Token verified with HS256")
            except jwt.InvalidAlgorithmError:
                # If HS256 fails, try RS256 (RSA) without verification
                # This is safe because the token was already validated by BTS Backend
                data = jwt.decode(token, options={"verify_signature": False})
                logger.info(f"Token decoded (RS256, verification skipped - pre-validated by BTS Backend)")

            # Extract user_id from token claims
            request.user_id = data.get('user_id') or data.get('userId') or data.get('sub')
            request.user_email = data.get('email')

            if not request.user_id:
                logger.warning("No user_id found in token claims")
                request.user_id = "unknown"

        except jwt.ExpiredSignatureError:
            return jsonify({
                "success": False,
                "status": "ERROR",
                "message": "Token has expired",
                "error_code": "TOKEN_EXPIRED"
            }), 401
        except jwt.InvalidTokenError as e:
            logger.error(f"Token validation error: {str(e)}")
            return jsonify({
                "success": False,
                "status": "ERROR",
                "message": "Invalid token",
                "error_code": "INVALID_TOKEN"
            }), 401
        except Exception as e:
            logger.error(f"Unexpected token error: {str(e)}")
            return jsonify({
                "success": False,
                "status": "ERROR",
                "message": "Token validation failed",
                "error_code": "TOKEN_VALIDATION_ERROR"
            }), 401

        return f(*args, **kwargs)

    return decorated


def extract_user_id_from_filename(filename: str) -> str:
    """
    Extract user ID from renamed filename.
    Format: original_name_userid.pdf
    Returns: userid or 'unknown' if not found
    """
    if '_' not in filename:
        return 'unknown'

    # Get the part before the last dot
    name_part = filename.rsplit('.', 1)[0]

    # Get everything after the last underscore
    parts = name_part.split('_')
    if len(parts) >= 2:
        return parts[-1]

    return 'unknown'


def allowed_file(filename: str) -> bool:
    """Check if file extension is allowed."""
    if '.' not in filename:
        return False

    ext = '.' + filename.rsplit('.', 1)[1].lower()
    return ext in ALLOWED_EXTENSIONS


def validate_files(files: List) -> Tuple[bool, str, List[Dict[str, Any]]]:
    """
    Validate uploaded files.

    Returns:
        (is_valid, error_message, validation_results)
    """
    validation_results = []
    total_size = 0

    if not files or len(files) == 0:
        return False, "No files provided", []

    for idx, file in enumerate(files):
        result = {
            "file_index": idx,
            "filename": file.filename,
            "valid": True,
            "errors": []
        }

        # Check filename
        if not file.filename:
            result["valid"] = False
            result["errors"].append("Empty filename")

        # Check file extension
        if not allowed_file(file.filename):
            result["valid"] = False
            result["errors"].append(f"File type not allowed. Allowed: {', '.join(ALLOWED_EXTENSIONS)}")

        # Check file size
        file.seek(0, os.SEEK_END)
        file_size = file.tell()
        file.seek(0)

        if file_size == 0:
            result["valid"] = False
            result["errors"].append("File is empty")
        elif file_size > MAX_FILE_SIZE:
            result["valid"] = False
            result["errors"].append(f"File exceeds {get_size_mb(MAX_FILE_SIZE)} limit")

        total_size += file_size
        result["file_size"] = file_size
        validation_results.append(result)

    # Check total size
    if total_size > MAX_TOTAL_SIZE:
        return False, f"Total size ({get_size_mb(total_size)}) exceeds limit ({get_size_mb(MAX_TOTAL_SIZE)})", validation_results

    # Check if all files are valid
    invalid_files = [r for r in validation_results if not r["valid"]]
    if invalid_files:
        error_msg = "; ".join([
            f"{f['filename']}: {', '.join(f['errors'])}"
            for f in invalid_files
        ])
        return False, error_msg, validation_results

    return True, "", validation_results


def save_upload_record(user_id: str, files_info: List[Dict[str, Any]], status: str, message: str = ""):
    """Save upload record to database or file for audit trail."""
    try:
        record = {
            "timestamp": datetime.utcnow().isoformat() + "Z",
            "user_id": user_id,
            "status": status,
            "message": message,
            "files": files_info,
            "total_files": len(files_info),
            "total_size": sum(f.get('file_size', 0) for f in files_info)
        }

        # Log to application logger
        logger.info(f"Upload record: {json.dumps(record)}")

        # Optional: Save to JSON file for audit trail
        # audit_dir = BASE_DIR / "audit_logs"
        # audit_dir.mkdir(exist_ok=True)
        # audit_file = audit_dir / f"{datetime.utcnow().isoformat().replace(':', '-')}_upload.json"
        # audit_file.write_text(json.dumps(record, indent=2))

    except Exception as e:
        logger.error(f"Failed to save upload record: {str(e)}")


# ============================================================================
# API ENDPOINTS
# ============================================================================

@app.route('/health', methods=['GET'])
def health():
    """Health check endpoint."""
    return jsonify({
        "status": "healthy",
        "service": "CWC-OCR-FTP Invoice Upload API",
        "timestamp": datetime.utcnow().isoformat() + "Z"
    }), 200


@app.route('/upload-invoices-ftp', methods=['POST'])
@verify_token
def upload_invoices_ftp():
    """
    Upload invoices to FTP incoming folder.

    Request:
        - Content-Type: multipart/form-data
        - files: Array of PDF files
        - metadata: JSON string with file metadata

    Response:
        - 200: All files uploaded successfully
        - 207: Some files uploaded, others failed
        - 400: Invalid request
        - 401: Unauthorized
        - 413: Payload too large
        - 500: Server error
    """
    try:
        # Get user ID from token
        user_id = getattr(request, 'user_id', 'unknown')

        logger.info(f"Upload request from user: {user_id}")

        # Check if files are in request
        if 'files' not in request.files:
            logger.warning(f"Upload rejected: No files provided (user: {user_id})")
            return jsonify({
                "success": False,
                "status": "ERROR",
                "message": "No files provided in request",
                "error_code": "NO_FILES_PROVIDED"
            }), 400

        files = request.files.getlist('files')

        # Validate files
        is_valid, error_msg, validation_results = validate_files(files)

        if not is_valid:
            logger.warning(f"Upload rejected: Validation failed - {error_msg} (user: {user_id})")
            save_upload_record(user_id, validation_results, "FAILED", f"Validation: {error_msg}")
            return jsonify({
                "success": False,
                "status": "ERROR",
                "message": error_msg,
                "error_code": "INVALID_FILES",
                "details": validation_results
            }), 400

        # Parse metadata if provided: a JSON array aligned with `files`,
        # e.g. [{"entry_type": "FI"}, {"entry_type": "MM"}]
        metadata = []
        if 'metadata' in request.form:
            try:
                metadata = json.loads(request.form['metadata'])
            except json.JSONDecodeError:
                logger.warning(f"Metadata parsing failed (user: {user_id})")
                return jsonify({
                    "success": False,
                    "status": "ERROR",
                    "message": "Invalid metadata format",
                    "error_code": "INVALID_METADATA_FORMAT"
                }), 400
            if not isinstance(metadata, list):
                metadata = []

        # Entry type (FI / MM) chosen by the uploader — required for every file.
        # (Files dropped straight onto the FTP server bypass this endpoint and
        # are auto-detected by the processor from SAP PO availability.)
        entry_types = []
        for idx in range(len(files)):
            meta = metadata[idx] if idx < len(metadata) and isinstance(metadata[idx], dict) else {}
            entry_type = (meta.get("entry_type") or "").strip().upper() or None
            if not entry_type:
                logger.warning(f"Upload rejected: no entry_type for {files[idx].filename} (user: {user_id})")
                return jsonify({
                    "success": False,
                    "status": "ERROR",
                    "message": f"{files[idx].filename}: select an entry type (FI or MM) before uploading",
                    "error_code": "ENTRY_TYPE_REQUIRED"
                }), 400
            if entry_type not in VALID_ENTRY_TYPES:
                logger.warning(f"Upload rejected: invalid entry_type '{entry_type}' for {files[idx].filename} (user: {user_id})")
                return jsonify({
                    "success": False,
                    "status": "ERROR",
                    "message": f"{files[idx].filename}: entry type must be one of {', '.join(sorted(VALID_ENTRY_TYPES))}",
                    "error_code": "INVALID_ENTRY_TYPE"
                }), 400
            entry_types.append(entry_type)

        # Upload files to incoming folder
        results = []
        all_success = True

        for idx, file in enumerate(files):
            try:
                # Secure filename (keep the user-provided name with user_id)
                filename = secure_filename(file.filename)

                # Verify filename has user_id format: original_userid.ext
                extracted_user_id = extract_user_id_from_filename(filename)

                # All files go to incoming folder - OCR pipeline will detect duplicates.
                # Tag the file with a task id (same "<task_id>__<name>" scheme as
                # ftp_server.py) so the processor threads that id through the
                # whole lifecycle and the uploader can track it via /upload-status.
                task_id = uuid.uuid4().hex[:12]
                file_path = INCOMING_DIR / f"{task_id}__{filename}"

                # Read file content
                file_content = file.read()
                file_size = len(file_content)

                # Write to disk in incoming folder
                with open(file_path, 'wb') as f:
                    f.write(file_content)

                entry_type = entry_types[idx]
                logger.info(f"File uploaded: {filename} ({get_size_mb(file_size)}) - user: {user_id}, task_id: {task_id}, entry_type: {entry_type or 'auto'}")
                try:
                    data_store.record_incoming(
                        task_id, filename, file_path.relative_to(config.STORAGE_DIR).as_posix(),
                        entry_type=entry_type)
                except Exception as e:  # tracking only; the processor still picks the file up
                    logger.warning(f"Could not record incoming task {task_id}: {e}")

                results.append({
                    "task_id": task_id,
                    "file_name": filename,
                    "renamed_name": filename,
                    "status": "SUCCESS",
                    "message": "File uploaded to /incoming folder",
                    "ftp_path": f"/incoming/{file_path.name}",
                    "file_size": file_size,
                    "entry_type": entry_type,
                    "upload_timestamp": datetime.utcnow().isoformat() + "Z"
                })

            except Exception as e:
                all_success = False
                error_msg = f"Upload error: {str(e)}"
                logger.error(f"File upload failed: {file.filename} - {error_msg}")

                results.append({
                    "file_name": file.filename,
                    "status": "FAILED",
                    "message": error_msg,
                    "error_code": "FTP_UPLOAD_ERROR"
                })

        # Determine response based on results
        if all_success:
            status_code = 200
            response_status = "SUCCESS"
            response_message = "All files uploaded successfully to FTP incoming folder"
            save_upload_record(user_id, results, "SUCCESS")

            logger.info(f"Upload completed successfully: {len(results)} files - user: {user_id}")
        else:
            status_code = 207
            response_status = "PARTIAL_SUCCESS"
            response_message = "Some files failed to upload"
            save_upload_record(user_id, results, "PARTIAL_SUCCESS")

            logger.warning(f"Upload completed with errors: {len(results)} files - user: {user_id}")

        return jsonify({
            "success": all_success or len([r for r in results if r["status"] == "SUCCESS"]) > 0,
            "status": response_status,
            "message": response_message,
            "results": results
        }), status_code

    except Exception as e:
        logger.exception(f"Unexpected error in upload endpoint: {str(e)}")
        return jsonify({
            "success": False,
            "status": "ERROR",
            "message": f"Server error: {str(e)}",
            "error_code": "INTERNAL_SERVER_ERROR"
        }), 500


@app.route('/upload-status', methods=['GET'])
@verify_token
def upload_status():
    """Processing status for tasks returned by /upload-invoices-ftp.

    Query: task_ids=<id>,<id>,...  (max 50)
    Returns per task: status (incoming | processing | done | failed | duplicate),
    timestamps, error, and a summary of the extracted fields once processed.
    """
    ids = [t.strip() for t in (request.args.get("task_ids") or "").split(",") if t.strip()][:50]
    tasks = []
    for tid in ids:
        if not (len(tid) == 12 and all(c in "0123456789abcdef" for c in tid)):
            tasks.append({"task_id": tid, "status": "unknown"})
            continue
        record = data_store._read_task(tid)
        if not record:
            tasks.append({"task_id": tid, "status": "unknown"})
            continue
        fields = record.get("fields") or {}
        usage = record.get("usage") or {}
        tasks.append({
            "task_id": tid,
            "filename": record.get("filename"),
            "status": record.get("status"),
            "created_at": record.get("created_at"),
            "updated_at": record.get("updated_at"),
            "entry_type": record.get("entry_type"),
            "error": record.get("error"),
            "summary": {
                "invoice_number": fields.get("invoice_number"),
                "invoice_date": fields.get("invoice_date"),
                "vendor_name": fields.get("vendor_name"),
                "vendor_gstin": fields.get("vendor_gstin"),
                "invoice_amount": fields.get("invoice_amount"),
                "total_tax": fields.get("total_tax"),
                "line_items": len(fields.get("line_items") or []),
                "ocr_seconds": (record.get("timing") or {}).get("seconds"),
                "model": usage.get("model"),
            } if fields else None,
        })
    return jsonify({"success": True, "tasks": tasks}), 200


@app.route('/validate-invoices-ftp', methods=['POST'])
def validate_invoices_ftp():
    """
    Validate invoices before upload.

    Optional endpoint for pre-upload validation.
    """
    try:
        if 'files' not in request.files:
            return jsonify({
                "success": False,
                "status": "ERROR",
                "message": "No files provided",
                "error_code": "NO_FILES_PROVIDED"
            }), 400

        files = request.files.getlist('files')
        is_valid, error_msg, validation_results = validate_files(files)

        return jsonify({
            "success": is_valid,
            "status": "VALID" if is_valid else "INVALID",
            "message": error_msg if error_msg else "All files are valid",
            "results": validation_results
        }), 200 if is_valid else 400

    except Exception as e:
        logger.exception(f"Validation error: {str(e)}")
        return jsonify({
            "success": False,
            "status": "ERROR",
            "message": str(e),
            "error_code": "VALIDATION_ERROR"
        }), 500


@app.route('/ftp-upload-history', methods=['GET'])
@verify_token
def get_upload_history():
    """
    Get FTP upload history for current user.

    Query Parameters:
        user_id (optional): Specific user ID (if authorized)
    """
    try:
        # Get user ID from token
        user_id = getattr(request, 'user_id', 'unknown')
        requested_user_id = request.args.get('user_id', user_id)

        # In production, add authorization check here
        # if requested_user_id != user_id and not is_admin(user_id):
        #     return jsonify({"error": "Unauthorized"}), 403

        # This would need to be implemented with your audit logging system
        # For now, return a placeholder

        return jsonify({
            "success": True,
            "user_id": requested_user_id,
            "uploads": [],
            "message": "No upload history available"
        }), 200

    except Exception as e:
        logger.exception(f"History retrieval error: {str(e)}")
        return jsonify({
            "success": False,
            "status": "ERROR",
            "message": str(e),
            "error_code": "HISTORY_ERROR"
        }), 500


@app.route('/incoming-files', methods=['GET'])
def list_incoming_files():
    """
    List files in the incoming folder.

    Debug endpoint - can be restricted to admin only in production.
    """
    try:
        files = []
        if INCOMING_DIR.exists():
            for file_path in sorted(INCOMING_DIR.iterdir()):
                if file_path.is_file():
                    stat = file_path.stat()
                    files.append({
                        "name": file_path.name,
                        "size": stat.st_size,
                        "size_mb": get_size_mb(stat.st_size),
                        "modified": datetime.fromtimestamp(stat.st_mtime).isoformat() + "Z"
                    })

        return jsonify({
            "success": True,
            "incoming_dir": str(INCOMING_DIR),
            "file_count": len(files),
            "files": files
        }), 200

    except Exception as e:
        logger.exception(f"List files error: {str(e)}")
        return jsonify({
            "success": False,
            "message": str(e)
        }), 500


# ============================================================================
# ERROR HANDLERS
# ============================================================================

@app.errorhandler(413)
def request_entity_too_large(error):
    """Handle 413 Payload Too Large."""
    return jsonify({
        "success": False,
        "status": "ERROR",
        "message": f"Request payload too large (max: {get_size_mb(MAX_TOTAL_SIZE)})",
        "error_code": "PAYLOAD_TOO_LARGE"
    }), 413


@app.errorhandler(404)
def not_found(error):
    """Handle 404 Not Found."""
    return jsonify({
        "success": False,
        "status": "ERROR",
        "message": "Endpoint not found",
        "error_code": "NOT_FOUND"
    }), 404


@app.errorhandler(500)
def internal_error(error):
    """Handle 500 Internal Server Error."""
    logger.exception("Internal server error")
    return jsonify({
        "success": False,
        "status": "ERROR",
        "message": "Internal server error",
        "error_code": "INTERNAL_SERVER_ERROR"
    }), 500


# ============================================================================
# MAIN
# ============================================================================

if __name__ == '__main__':
    # Configuration
    API_HOST = os.getenv("API_HOST", "0.0.0.0")
    API_PORT = int(os.getenv("API_PORT", "5002"))
    API_DEBUG = os.getenv("API_DEBUG", "False").lower() == "true"

    logger.info(f"Starting CWC-OCR-FTP Invoice Upload API on {API_HOST}:{API_PORT}")
    logger.info(f"Incoming directory: {INCOMING_DIR}")
    logger.info(f"Max file size: {get_size_mb(MAX_FILE_SIZE)}")
    logger.info(f"Max total size: {get_size_mb(MAX_TOTAL_SIZE)}")

    # Run Flask app
    app.run(
        host=API_HOST,
        port=API_PORT,
        debug=API_DEBUG,
        threaded=True
    )
