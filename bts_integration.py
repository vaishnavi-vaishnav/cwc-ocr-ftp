"""
BTS Integration Hook
Bridges the existing FTP-OCR pipeline with BTS database/SAP/S3 workflow
"""

import logging
from typing import Dict, Optional

import config
from database import Database
from sap_service import SAPService
from aws_s3 import S3Service
from email_service import EmailService
from bts_processor import BTSInvoiceProcessor

logger = logging.getLogger(__name__)

# Global instances (lazy-loaded)
_db = None
_sap = None
_s3 = None
_email = None
_bts_processor = None


def get_bts_processor() -> BTSInvoiceProcessor:
    """Get or create BTS processor instance"""
    global _db, _sap, _s3, _email, _bts_processor

    if _bts_processor is not None:
        return _bts_processor

    try:
        # Initialize database
        _db = Database(config.DB_CONNECTION_STRING)

        # Initialize SAP service
        _sap = SAPService(
            base_url=config.SAP_BASE_URL,
            username=config.SAP_USER,
            password=config.SAP_PASSWORD,
            client_id=config.SAP_CLIENT_ID,
            timeout=config.SAP_TIMEOUT,
            retries=config.SAP_RETRIES
        )

        # Initialize S3 service
        _s3 = S3Service(
            access_key=config.AWS_ACCESS_KEY,
            secret_key=config.AWS_SECRET_KEY,
            bucket_name=config.AWS_S3_BUCKET,
            region=config.AWS_S3_REGION
        )

        # Initialize email service
        _email = EmailService(
            smtp_server=config.SMTP_SERVER,
            smtp_port=config.SMTP_PORT,
            username=config.SMTP_USERNAME,
            password=config.SMTP_PASSWORD,
            sender_email=config.SENDER_EMAIL
        )

        # Create BTS processor
        _bts_processor = BTSInvoiceProcessor(
            db=_db,
            sap=_sap,
            s3=_s3,
            email=_email
        )

        logger.info("✅ BTS processor initialized")
        return _bts_processor

    except Exception as e:
        logger.error(f"❌ Failed to initialize BTS processor: {str(e)}")
        raise


def process_with_bts(file_path: str, ocr_data: Dict) -> Optional[Dict]:
    """
    Hook function to process invoice through BTS workflow
    Called after OCR extraction in processor.py

    Args:
        file_path: Path to the invoice PDF
        ocr_data: Extracted OCR data (from /extract API)

    Returns:
        BTS processing result dict with status and details
    """
    try:
        if not ocr_data or not ocr_data.get('success'):
            logger.warning(f"⚠️  OCR extraction unsuccessful: {ocr_data}")
            return None

        logger.info(f"🚀 Processing with BTS: {file_path}")

        # Get processor
        processor = get_bts_processor()

        # Extract the fields from OCR response
        extracted_fields = ocr_data.get('fields') or {}

        # Prepare OCR data in expected format
        bts_ocr_data = {
            'invoiceNumber': extracted_fields.get('invoice_number') or extracted_fields.get('invoiceNumber'),
            'invoiceAmount': extracted_fields.get('invoice_amount') or extracted_fields.get('invoiceAmount'),
            'invoiceDate': extracted_fields.get('invoice_date') or extracted_fields.get('invoiceDate'),
            'vendorName': extracted_fields.get('vendor_name') or extracted_fields.get('vendorName'),
            'vendorGST': extracted_fields.get('vendor_gstin') or extracted_fields.get('vendorGST'),
            'vendorPAN': extracted_fields.get('vendor_pan') or extracted_fields.get('vendorPAN'),
            'lineItems': extracted_fields.get('line_items') or extracted_fields.get('lineItems') or [],
            'consigneeUserId': extracted_fields.get('consignee_user_id') or extracted_fields.get('consigneeUserId')
        }

        # Process invoice through BTS workflow
        result = processor.process_invoice(file_path, bts_ocr_data)

        if result['status'] == 'SUCCESS':
            logger.info(f"✅ BTS processing successful: BTS_NO={result['bts_no']}")
        else:
            logger.error(f"❌ BTS processing failed: {result['error']}")

        return result

    except Exception as e:
        logger.error(f"❌ Error in BTS processing: {str(e)}")
        return {
            'status': 'FAILED',
            'error': str(e),
            'file': file_path
        }


def cleanup():
    """Cleanup resources"""
    global _db

    if _db:
        _db.close()
        logger.info("✅ Database connection closed")
