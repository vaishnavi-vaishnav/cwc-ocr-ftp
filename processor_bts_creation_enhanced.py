"""
Enhanced FTP Invoice Processor with Complete BTS Creation Flow

This implements the BTS creation logic similar to BTS_GEM:
1. SAP vendor lookup via GST/PAN
2. Extract vendor details (lifnr, ebeln, location, division, user)
3. Generate BTS_NO (10-digit auto-increment)
4. Determine ENTRY_TYPE (MM with PO, or FI without PO)
5. Insert into invoice_entries table
6. Create/update vendor in users table
7. Upload documents to S3
8. Store metadata in ZBTS_M_DOCUMENTS
9. Create payment transaction record
10. Send email notifications (if FI type)
"""

import logging
import pyodbc
from datetime import datetime
from typing import Optional, Dict
import boto3
from database import Database
from sap_service import SAPService
from aws_s3 import S3Service
from email_service import EmailService

logger = logging.getLogger(__name__)

class BTSCreationService:
    """Service for creating BTS records from FTP invoices"""

    def __init__(self, db_connection_string: str, sap_service: SAPService, s3_service: S3Service, email_service: EmailService):
        self.db_connection_string = db_connection_string
        self.sap_service = sap_service
        self.s3_service = s3_service
        self.email_service = email_service
        self.connection = None

    def connect_db(self):
        """Establish database connection"""
        try:
            self.connection = pyodbc.connect(self.db_connection_string)
            logger.info("Database connected")
            return True
        except Exception as e:
            logger.error(f"❌ Database connection failed: {str(e)}")
            return False

    def close_db(self):
        """Close database connection"""
        if self.connection:
            self.connection.close()
            logger.info("Database connection closed")

    def get_next_bts_no(self) -> str:
        """
        Generate next BTS_NO (10-digit auto-incremented starting from 1000000000)
        """
        try:
            cursor = self.connection.cursor()

            # Get max BTS_NO
            cursor.execute("SELECT MAX(CAST(BTS_NO AS BIGINT)) FROM invoice_entries WHERE ISNUMERIC(BTS_NO) = 1")
            max_bts = cursor.fetchone()[0]

            if max_bts:
                next_numeric = max_bts + 1
            else:
                next_numeric = 1000000000

            next_bts_no = f"{next_numeric:010d}"
            cursor.close()

            logger.info(f"🔢 Generated BTS_NO: {next_bts_no}")
            return next_bts_no

        except Exception as e:
            logger.error(f"❌ Error generating BTS_NO: {str(e)}")
            return None

    def normalize_vendor_code(self, vendor_code: str) -> str:
        """
        Normalize vendor code to 10-digit padded format
        Example: "10500000" → "0010500000"
        """
        return str(vendor_code).zfill(10)

    def determine_entry_type(self, ebeln) -> str:
        """
        Determine ENTRY_TYPE based on PO availability
        - MM: Materials Management (with PO - single or multiple)
        - FI: Finance (without PO)

        Args:
            ebeln: str (single PO), list (multiple POs), or None (no PO)
        """
        if ebeln:
            if isinstance(ebeln, list):
                if len(ebeln) == 1:
                    logger.info(f"Entry Type: MM (with single PO: {ebeln[0]})")
                    return "MM"
                else:
                    logger.info(f"Entry Type: MM (with {len(ebeln)} POs - pending selection)")
                    return "MM"
            else:
                # Single PO string
                logger.info(f"Entry Type: MM (with PO: {ebeln})")
                return "MM"
        else:
            logger.info(f"⚠️  Entry Type: FI (no PO)")
            return "FI"

    def determine_org_type(self, invoice_location: str) -> str:
        """
        Determine ORG_TYPE from invoice location
        - 1000: Corporate Office → "10"
        - Others: Regional Office → "15"
        """
        if invoice_location == "1000":
            return "10"
        else:
            return "15"

    def create_bts_record(
        self,
        invoice_data: Dict,
        vendor_details: Dict,
        bts_no: str,
        created_by_emp_id: str = None,
        entry_type: str = None,
    ) -> bool:
        """
        Create BTS record in invoice_entries table

        Args:
            invoice_data: OCR extracted invoice data
            vendor_details: SAP vendor details (with vendor details + PO info from SAP)
            bts_no: Generated BTS number
            created_by_emp_id: Logged-in user's employee ID (e.g., 'SHIVK')
            entry_type: 'FI' / 'MM' chosen at upload; None = derive from PO availability
        """
        try:
            cursor = self.connection.cursor()

            # Extract and normalize vendor code
            vendor_code = self.normalize_vendor_code(vendor_details['lifnr'])

            # Handle PO contract (ebeln can be: None, str, or list)
            import json
            ebeln = vendor_details.get('ebeln')
            po_objects = vendor_details.get('po_objects')  # Full PO objects
            po_contract = None
            status = 'Invoice Submitted'
            po_list_str = None  # For storing multiple POs as JSON string

            if ebeln:
                if isinstance(ebeln, list):
                    if len(ebeln) == 1:
                        # Single PO in list
                        po_contract = ebeln[0]
                        status = 'Invoice Submitted'
                        logger.info(f"Single PO found: {po_contract}")
                    else:
                        # Multiple POs - store full objects as JSON, mark for manual selection
                        po_contract = None
                        # Store full PO objects as JSON array
                        if po_objects:
                            po_list_str = json.dumps(po_objects)
                            logger.info(f"Multiple POs stored as JSON: {len(po_objects)} objects")
                        else:
                            # Fallback: Create JSON with only ebeln data if po_objects unavailable
                            po_list_str = json.dumps([{"ebeln": po} for po in ebeln])
                            logger.warning(f"po_objects unavailable, creating JSON from ebeln list: {len(ebeln)} objects")
                        status = 'Pending PO Selection'  # User must select from dropdown
                        logger.info(f"Multiple POs found ({len(ebeln)}): {ebeln}. First: {po_contract}, Status: Pending PO Selection")
                else:
                    # Single PO as string (backward compatibility)
                    po_contract = ebeln
                    status = 'Invoice Submitted'

            # Determine entry type (uploader's choice wins over PO-based detection)
            entry_type = entry_type or self.determine_entry_type(ebeln)

            # Determine org type
            org_type = self.determine_org_type(vendor_details.get('zinitPlant', '1000'))

            # Calculate gross amount (invoice_amount - total_tax)
            invoice_amount = float(invoice_data.get('invoice_amount', 0))
            total_tax = float(invoice_data.get('total_tax', 0))
            gross_amount = invoice_amount - total_tax

            # Build insert query
            # NOTE: PO_LIST is NOT in invoice_entries - it's stored in FTP_INVOICES only
            insert_query = """
            INSERT INTO invoice_entries (
                BTS_NO,
                bill_No,
                STATUS,
                VENDOR_CODE,
                VENDOR_NAME,
                GROSS_AMOUNT,
                TOTAL_TAX,
                PO_CONTRACT,
                ENTRY_TYPE,
                INVOICE_LOCATION,
                DIVISION_NAME,
                GEM_TYPE,
                BTS_ENTRY_DATE,
                PENDING_WITH,
                CREATED_BY,
                RESPONSIBLE_PERSON,
                ORG_TYPE,
                BILL_AMOUNT,
                NET_PAYABLE,
                BILL_DATE,
                CHALLAN_NO,
                BILL_TYPE,
                BILL_CATEGORY,
                PROCUREMENT_TYPE,
                Remarks
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """

            # Extract fields from OCR response (nested in invoice_data['fields'])
            fields = invoice_data.get('fields', {})

            # Extract invoice details from OCR fields
            ocr_invoice_number = fields.get('invoice_number') or fields.get('bill_number')
            ocr_invoice_date = fields.get('invoice_date')
            ocr_invoice_amount = float(fields.get('invoice_amount', 0)) if fields.get('invoice_amount') else invoice_amount
            ocr_total_tax = float(fields.get('total_tax', 0)) if fields.get('total_tax') else total_tax
            ocr_gross_amount = ocr_invoice_amount - ocr_total_tax if ocr_invoice_amount and ocr_total_tax else gross_amount

            logger.info(f"📊 OCR Extracted Fields: invoice_number={ocr_invoice_number}, amount={ocr_invoice_amount}, tax={ocr_total_tax}, date={ocr_invoice_date}")

            # Use logged-in user's emp_id for CREATED_BY
            created_by = created_by_emp_id or 'unknown'
            logger.info(f"👤 CREATED_BY (logged-in emp_id): {created_by}")

            # Extract SAP vendor details
            # For single PO: use that PO's details (zinitPlant, ekgrp, ernam)
            # For multiple POs: store blank initially, wait for user selection

            if isinstance(po_contract, str) and po_contract:
                # Single PO case
                invoice_location = vendor_details.get('zinitPlant') or ''
                division_name = vendor_details.get('ekgrp') or ''
                pending_with = vendor_details.get('ernam') or ''
                logger.info(f"✅ Single PO: Location={invoice_location}, Division={division_name}, Pending_With={pending_with}")
            elif isinstance(po_contract, list) and len(po_contract) == 1:
                # Single PO in list
                invoice_location = vendor_details.get('zinitPlant') or ''
                division_name = vendor_details.get('ekgrp') or ''
                pending_with = vendor_details.get('ernam') or ''
                po_contract = po_contract[0]  # Extract single PO from list
                logger.info(f"✅ Single PO (from list): Location={invoice_location}, Division={division_name}, Pending_With={pending_with}")
            elif isinstance(po_contract, list) and len(po_contract) > 1:
                # Multiple POs - store NULL for manual selection
                po_count = len(po_contract)
                invoice_location = None  # NULL in DB
                division_name = None  # NULL in DB
                pending_with = None  # NULL in DB
                po_contract = None  # Will be set after user selection
                logger.info(f"⚠️  Multiple POs ({po_count} items): Location/Division/Pending_With NULL until user selects")
            elif status == 'Pending PO Selection':
                # Multiple POs (po_contract was already cleared above) - NULL until the
                # user picks a PO on FTP Invoices (edit icon -> select-po)
                invoice_location = None  # NULL in DB
                division_name = None  # NULL in DB
                pending_with = None  # NULL in DB
                logger.info(f"⚠️  Multiple POs ({len(ebeln)} items): Location/Division/Pending_With NULL until user selects")
            else:
                # No PO (FI type) - location / division / approver are chosen on the
                # FTP Invoices screen (edit icon -> select-fi), like PO selection
                invoice_location = None  # NULL in DB
                division_name = None  # NULL in DB
                pending_with = None  # NULL in DB
                status = 'Pending FI Selection'
                logger.info("⚠️  FI Type (no PO): Location/Division/Pending_With NULL until user selects (Pending FI Selection)")

            # RESPONSIBLE_PERSON always from uname
            responsible_person = vendor_details.get('uname') or ''

            # PROCUREMENT_TYPE default
            procurement_type = 'M'

            # Remarks always empty
            remarks = ''

            insert_values = (
                bts_no,                                          # BTS_NO
                ocr_invoice_number,                              # bill_No (from OCR)
                status,                                          # STATUS (Invoice Submitted or Pending PO Selection)
                vendor_code,                                     # VENDOR_CODE
                vendor_details.get('name'),                      # VENDOR_NAME
                ocr_gross_amount,                                # GROSS_AMOUNT (from OCR: amount - tax)
                ocr_total_tax,                                   # TOTAL_TAX (from OCR)
                po_contract,                                     # PO_CONTRACT (single PO or None for multiple/FI)
                entry_type,                                      # ENTRY_TYPE (MM or FI)
                invoice_location,                                # INVOICE_LOCATION (from first PO or vendor)
                division_name,                                   # DIVISION_NAME (from first PO or vendor)
                'OCR',                                           # GEM_TYPE (FTP processed)
                datetime.now().strftime('%Y-%m-%d'),             # BTS_ENTRY_DATE
                pending_with,                                    # PENDING_WITH (from first PO or vendor)
                created_by,                                      # CREATED_BY (logged-in emp_id)
                responsible_person,                              # RESPONSIBLE_PERSON (from uname)
                org_type,                                        # ORG_TYPE
                ocr_invoice_amount,                              # BILL_AMOUNT (from OCR)
                ocr_invoice_amount,                              # NET_PAYABLE (same as BILL_AMOUNT)
                ocr_invoice_date,                                # BILL_DATE (from OCR)
                ocr_invoice_number,                              # CHALLAN_NO (invoice number)
                'first_bill',                                    # BILL_TYPE
                'bill',                                          # BILL_CATEGORY
                procurement_type,                                # PROCUREMENT_TYPE (default 'M')
                remarks                                          # Remarks (empty string)
            )
            cursor.execute(insert_query, insert_values)
            self.connection.commit()

            logger.info(f"BTS {bts_no} inserted into invoice_entries")
            cursor.close()
            return True

        except Exception as e:
            logger.error(f"❌ Error creating BTS record: {str(e)}")
            return False

    def create_or_update_vendor(self, vendor_details: Dict) -> bool:
        """
        Create vendor in users table if not exists
        """
        try:
            cursor = self.connection.cursor()

            vendor_code = self.normalize_vendor_code(vendor_details['lifnr'])
            vendor_code_raw = str(vendor_details['lifnr'])

            # Check if vendor exists
            cursor.execute(
                "SELECT COUNT(*) FROM users WHERE vendor_code = ? OR vendor_code = ?",
                (vendor_code, vendor_code_raw)
            )

            if cursor.fetchone()[0] == 0:
                # New vendor, insert
                insert_query = """
                INSERT INTO users (ID, VENDOR_CODE, USERNAME, ROLE, PASSWORD, phone, ACTIVE)
                VALUES ((SELECT ISNULL(MAX(ID),0) + 1 FROM users),  ?, ?, '3', ?, ?, '1')
                """

                # Use simple default password (skip werkzeug hashing to avoid scrypt compatibility issues)
                # In production, this should use a proper password hashing library
                default_password = "Default@123"  # Simple default - will be hashed by DB constraints if needed

                insert_values = (
                    vendor_code,
                    vendor_details.get('name'),
                    default_password,
                    vendor_details.get('contactNumber', ''),
                )

                try:
                    cursor.execute(insert_query, insert_values)
                    self.connection.commit()
                    logger.info(f"✅ Vendor {vendor_code} created in users table")
                except Exception as insert_error:
                    logger.warning(f"⚠️  Could not create vendor in users table (may already exist): {str(insert_error)}")
                    # Continue processing even if vendor creation fails
            else:
                logger.info(f"Vendor {vendor_code} already exists in users table")

            cursor.close()
            return True

        except Exception as e:
            logger.error(f"❌ Error creating vendor: {str(e)}")
            return False

    def upload_to_s3(self, file_path: str, file_content: bytes, bts_no: str) -> Optional[str]:
        """
        Upload invoice document to S3
        Path: s3://bucket/BTS/{BTS_NO}/{filename}
        """
        try:
            # Generate S3 key
            s3_key = f"BTS/{bts_no}/{file_path.split('/')[-1]}"

            # Upload to S3
            url = self.s3_service.upload_file(file_content, s3_key)

            if url:
                logger.info(f"Document uploaded to S3: {url}")
                return url
            else:
                logger.error(f"❌ Failed to upload to S3: {file_path}")
                return None

        except Exception as e:
            logger.error(f"❌ Error uploading to S3: {str(e)}")
            return None

    def store_document_metadata(
        self,
        bts_no: str,
        file_name: str,
        mime_type: str,
        s3_url: str
    ) -> bool:
        """
        Store document metadata in ZBTS_M_DOCUMENTS table
        """
        try:
            cursor = self.connection.cursor()

            insert_query = """
            INSERT INTO ZBTS_M_DOCUMENTS (
                BTS_NO,
                FILE_NAME,
                MIME_TYPE,
                INVOICE_FILE,
                FILE_TYPE
            ) VALUES (?, ?, ?, ?, 'Inv')
            """

            insert_values = (bts_no, file_name, mime_type, s3_url)

            cursor.execute(insert_query, insert_values)
            self.connection.commit()

            logger.info(f"Document metadata stored for BTS {bts_no}")
            cursor.close()
            return True

        except Exception as e:
            logger.error(f"❌ Error storing document metadata: {str(e)}")
            return False

    def create_payment_transaction(self, bts_no: str, invoice_data: Dict) -> bool:
        """
        Create payment transaction record in GemPaymentTransactions
        """
        try:
            cursor = self.connection.cursor()

            insert_query = """
            INSERT INTO GemPaymentTransactions (
                btsNo,
                transactionID,
                gemInvoiceNo,
                billNo,
                deductedAmount,
                deductionType,
                status
            ) VALUES (?, ?, ?, ?, '0.0', 'NA', 'Pending')
            """

            # Extract invoice number from fields
            fields = invoice_data.get('fields', {})
            ocr_invoice_number = fields.get('invoice_number') or fields.get('bill_number')

            insert_values = (
                bts_no,
                invoice_data.get('transaction_id', 'N/A'),
                ocr_invoice_number,
                ocr_invoice_number,
            )

            cursor.execute(insert_query, insert_values)
            self.connection.commit()

            logger.info(f"Payment transaction created for BTS {bts_no}")
            cursor.close()
            return True

        except Exception as e:
            logger.error(f"❌ Error creating payment transaction: {str(e)}")
            return False

    def record_ftp_invoice(
        self,
        bts_no: str,
        original_filename: str,
        file_path: str,
        file_size_kb: int,
        processing_duration_ms: int,
        ocr_model: str,
        ocr_cost_usd: float,
        ocr_cost_inr: float,
        vendor_lifnr: str,
        vendor_id_type: str,
        po_count: int,
        po_auto_assigned: bool,
        po_list: str = None,
        is_duplicate: bool = False,
        duplicate_of_bts_no: str = None,
        error_message: str = None,
        trace_id: str = None
    ) -> bool:
        """
        Record FTP invoice processing details in FTP_INVOICES table

        Args:
            po_list: All POs pipe-separated (e.g., "PO1|PO2|PO3")
        """
        try:
            cursor = self.connection.cursor()

            insert_query = """
            INSERT INTO FTP_INVOICES (
                BTS_NO, ORIGINAL_FILENAME, FILE_PATH, FILE_SIZE_KB,
                UPLOAD_TIMESTAMP, PROCESSING_STATUS, PROCESSING_DURATION_MS,
                OCR_MODEL, OCR_COST_USD, OCR_COST_INR,
                SAP_VENDOR_LIFNR, VENDOR_ID_TYPE, PO_COUNT, PO_AUTO_ASSIGNED,
                PO_LIST, IS_DUPLICATE, DUPLICATE_OF_BTS_NO, ERROR_MESSAGE, TRACE_ID
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """

            status = "failed" if error_message else "completed"

            insert_values = (
                bts_no,
                original_filename,
                file_path,
                file_size_kb,
                datetime.now(),
                status,
                processing_duration_ms,
                ocr_model,
                ocr_cost_usd,
                ocr_cost_inr,
                vendor_lifnr,
                vendor_id_type,
                po_count,
                1 if po_auto_assigned else 0,
                po_list,
                1 if is_duplicate else 0,
                duplicate_of_bts_no,
                error_message,
                trace_id
            )

            cursor.execute(insert_query, insert_values)
            self.connection.commit()

            logger.info(f"Recorded FTP invoice in FTP_INVOICES: {bts_no}")
            cursor.close()
            return True

        except Exception as e:
            logger.error(f"Error recording FTP invoice: {str(e)}")
            return False

    def send_notification_email(
        self,
        entry_type: str,
        bts_no: str,
        vendor_details: Dict,
        invoice_data: Dict
    ) -> bool:
        """
        Send email notification for FI type invoices (without PO)
        """
        try:
            if entry_type != 'FI':
                logger.info("ℹ️  Entry Type MM - skipping email notification")
                return True

            # Get assigned user for FI type
            cursor = self.connection.cursor()
            cursor.execute(
                "SELECT TOP 1 xassigned_email FROM BTS_M_GEM_WO_PO"
            )
            result = cursor.fetchone()
            cursor.close()

            if not result or not result[0]:
                logger.warning("⚠️  No assigned email found for FI type notification")
                return False

            assigned_email = result[0]

            # Email subject and body
            subject = f"Invoice Submitted - BTS No {bts_no}"

            # Extract invoice details from fields for email notification
            fields = invoice_data.get('fields', {})
            ocr_invoice_number = fields.get('invoice_number') or fields.get('bill_number')
            ocr_invoice_date = fields.get('invoice_date', 'N/A')
            ocr_invoice_amount = fields.get('invoice_amount', 'N/A')

            html_body = f"""
            <html>
            <body style="font-family: Arial, sans-serif;">
                <h2>Invoice Pending for Action</h2>
                <p>Dear Sir/Madam,</p>
                <p>This is to notify that the below Vendor Invoice has been Pending for your action.</p>

                <h3>Vendor Invoice Details</h3>
                <table border="1" cellpadding="10">
                    <tr><th>BTS No.</th><td>{bts_no}</td></tr>
                    <tr><th>Vendor Details</th><td>{vendor_details.get('lifnr')} - {vendor_details.get('name')}</td></tr>
                    <tr><th>Vendor Invoice No.</th><td>{ocr_invoice_number}</td></tr>
                    <tr><th>Vendor Invoice Date</th><td>{ocr_invoice_date}</td></tr>
                    <tr><th>Invoice Amount</th><td>₹{ocr_invoice_amount}</td></tr>
                </table>

                <p style="margin-top: 20px; color: #999;">
                    <em>Note: Please DO NOT REPLY! This is an Auto Generated mail alert.</em>
                </p>
            </body>
            </html>
            """

            # Send email
            try:
                success = self.email_service.send_email(
                    to_email=assigned_email,
                    subject=subject,
                    html_content=html_body
                )

                if success:
                    logger.info(f"📧 Email notification sent to {assigned_email}")
                else:
                    logger.warning(f"⚠️  Failed to send email to {assigned_email}")

                return success
            except Exception as email_error:
                logger.warning(f"⚠️  Email notification failed (non-critical): {str(email_error)}")
                # Continue processing even if email sending fails
                return False

        except Exception as e:
            logger.error(f"❌ Error in notification flow: {str(e)}")
            # Don't fail the entire process if notification fails
            return False

    def process_invoice(self, invoice_data: Dict) -> Optional[Dict]:
        """
        Complete BTS creation flow for FTP invoice

        Args:
            invoice_data: Dict containing:
                - task_id, display_name, file_path, trace_id
                - vendor_gstin, vendor_pan, vendor_id, vendor_id_type
                - fields (OCR fields), ocr_response (full OCR response)

        Returns: Dict with bts_no, vendor_code, entry_type, steps_completed if successful
        """
        import os
        import time
        import json

        # Track processing timing
        process_start_time = time.time()

        try:
            # Extract parameters from invoice_data
            vendor_gstin = invoice_data.get("vendor_gstin")
            vendor_pan = invoice_data.get("vendor_pan")
            file_path = invoice_data.get("file_path")
            trace_id = invoice_data.get("trace_id")

            # Calculate file size in KB
            file_size_kb = 0
            if file_path and os.path.exists(file_path):
                file_size_bytes = os.path.getsize(file_path)
                file_size_kb = file_size_bytes / 1024
                logger.info(f"📦 File size: {file_size_kb:.2f} KB ({file_size_bytes} bytes)")

            # Extract OCR model from task data (check multiple possible locations)
            ocr_model = (
                (invoice_data.get('ocr_response') or {}).get('usage', {}).get('model') or  # set by processor.py (primary)
                invoice_data.get('usage', {}).get('model') or  # usage.model
                invoice_data.get('model') or  # top-level model
                invoice_data.get('ocr_model') or  # alternative naming
                'unknown'
            )
            logger.info(f"🤖 OCR Model: {ocr_model}")

            # Step 1: Connect to database
            if not self.connect_db():
                return None

            logger.info("=" * 80)
            logger.info("🚀 STARTING BTS CREATION FOR FTP INVOICE")
            logger.info("=" * 80)

            # Step 2: SAP vendor lookup
            logger.info(f"\n📋 Step 1: SAP Vendor Lookup")
            logger.info(f"GST: {vendor_gstin}, PAN: {vendor_pan}")

            vendor_details = self.sap_service.get_vendor_details_by_gst_or_pan(
                gst_number=vendor_gstin,
                pan_number=vendor_pan
            )

            if not vendor_details:
                logger.error("❌ Vendor not found in SAP - cannot create BTS")
                self.close_db()
                return None

            logger.info(f"Vendor found: {vendor_details.get('name')} ({vendor_details.get('lifnr')})")

            # Step 3: Determine entry type
            # The uploader picks FI / MM on the Upload to FTP screen; files without
            # a choice (e.g. dropped straight onto the FTP server) fall back to
            # PO-based detection.
            logger.info(f"\n📋 Step 2: Determine Entry Type")
            requested_entry_type = (invoice_data.get('entry_type') or '').strip().upper() or None
            if requested_entry_type == 'FI':
                # FI invoices are booked without a PO — ignore any POs SAP returned
                if vendor_details.get('ebeln'):
                    logger.info(f"Entry Type: FI (selected at upload) — ignoring {len(vendor_details['ebeln']) if isinstance(vendor_details['ebeln'], list) else 1} SAP PO(s)")
                vendor_details = {**vendor_details, 'ebeln': None, 'po_objects': None}
                entry_type = 'FI'
            elif requested_entry_type == 'MM':
                if not vendor_details.get('ebeln'):
                    # MM invoices must be booked against a PO — don't create a BTS without one
                    error = f"No PO found in SAP for vendor {vendor_details.get('lifnr')} ({vendor_details.get('name')}) — cannot create MM invoice"
                    logger.error(f"❌ {error}")
                    self.close_db()
                    return {
                        "error": error,
                        "error_code": "NO_PO_FOUND",
                        "lifnr": vendor_details.get('lifnr'),
                        "vendor_name": vendor_details.get('name'),
                        "entry_type": 'MM',
                    }
                logger.info("Entry Type: MM (selected at upload)")
                entry_type = 'MM'
            else:
                entry_type = self.determine_entry_type(vendor_details.get('ebeln'))

            # Step 4: Generate BTS_NO
            logger.info(f"\n📋 Step 3: Generate BTS_NO")
            bts_no = self.get_next_bts_no()
            if not bts_no:
                logger.error("❌ Failed to generate BTS_NO")
                self.close_db()
                return None

            # Step 5: Insert BTS record
            logger.info(f"\n📋 Step 4: Insert BTS Record into Database")
            # Extract created_by_emp_id from invoice_data (from filename)
            created_by_emp_id = invoice_data.get('created_by_emp_id')
            if not self.create_bts_record(invoice_data, vendor_details, bts_no, created_by_emp_id, entry_type):
                logger.error("❌ Failed to create BTS record")
                self.close_db()
                return None

            # Step 6: Create/update vendor
            logger.info(f"\n📋 Step 5: Create/Update Vendor in Users Table")
            self.create_or_update_vendor(vendor_details)

            # Step 7: Upload to S3 (if file provided)
            logger.info(f"\n📋 Step 6: Upload Document to S3")
            s3_url = None
            if file_path:
                try:
                    with open(file_path, 'rb') as f:
                        file_content = f.read()
                    s3_url = self.upload_to_s3(file_path, file_content, bts_no)
                    if s3_url:
                        # Step 8: Store document metadata
                        logger.info(f"\n📋 Step 7: Store Document Metadata")
                        self.store_document_metadata(
                            bts_no,
                            file_path.split('/')[-1],
                            'application/pdf',
                            s3_url
                        )
                except Exception as s3_error:
                    logger.warning(f"⚠️  S3 upload skipped: {str(s3_error)}")
            else:
                logger.info("⚠️  No file provided - skipping S3 upload")

            # # Step 9: Create payment transaction
            # logger.info(f"\n📋 Step 8: Create Payment Transaction")
            # self.create_payment_transaction(bts_no, invoice_data)

            # Step 9: Send email notification (FI type only)
            logger.info(f"\n📋 Step 9: Send Email Notification")
            self.send_notification_email(entry_type, bts_no, vendor_details, invoice_data)

            # Success
            logger.info("\n" + "=" * 80)
            logger.info(f"BTS CREATION COMPLETED SUCCESSFULLY")
            logger.info(f"BTS_NO: {bts_no}")
            logger.info(f"VENDOR: {vendor_details.get('name')} ({vendor_details.get('lifnr')})")
            logger.info(f"ENTRY_TYPE: {entry_type}")
            logger.info(f"STATUS: {invoice_data}")
            logger.info("=" * 80)

            vendor_code = self.normalize_vendor_code(vendor_details['lifnr'])

            # Calculate PO info for FTP_INVOICES record
            ebeln = vendor_details.get('ebeln')
            po_objects = vendor_details.get('po_objects')
            po_count = 0
            po_auto_assigned = False
            po_list = None

            if ebeln:
                if isinstance(ebeln, list):
                    po_count = len(ebeln)
                    po_auto_assigned = (po_count == 1)
                    # Store all POs as JSON array of full objects (for multiple POs)
                    if po_count > 1:
                        if po_objects:
                            # Store full PO objects with all fields
                            po_list = json.dumps(po_objects)
                            logger.info(f"📋 Storing {po_count} POs as JSON (with full details): {len(po_list)} bytes")
                        else:
                            # Fallback: Create JSON with ebeln data if po_objects unavailable
                            po_list = json.dumps([{"ebeln": po} for po in ebeln])
                            logger.warning(f"⚠️  po_objects unavailable, storing {po_count} POs as JSON (ebeln only): {len(po_list)} bytes")
                    else:
                        po_list = None  # Single PO, no need for list
                else:
                    po_count = 1
                    po_auto_assigned = True
                    po_list = None  # Single PO, no need for list

            # Calculate processing duration
            process_end_time = time.time()
            processing_duration_ms = int((process_end_time - process_start_time) * 1000)
            logger.info(f"⏱️  Processing time: {processing_duration_ms} ms ({processing_duration_ms/1000:.2f} seconds)")

            # Record FTP invoice details BEFORE closing connection
            logger.info(f"\n📋 Step 10: Record FTP Invoice Details")
            try:
                self.record_ftp_invoice(
                    bts_no=bts_no,
                    original_filename=invoice_data.get('display_name', 'unknown'),
                    file_path=file_path or '',
                    file_size_kb=int(file_size_kb),
                    processing_duration_ms=processing_duration_ms,
                    ocr_model=ocr_model,
                    ocr_cost_usd=float(invoice_data.get('ocr_response', {}).get('cost', {}).get('usd', 0.0)),
                    ocr_cost_inr=float(invoice_data.get('ocr_response', {}).get('cost', {}).get('inr', 0.0)),
                    vendor_lifnr=vendor_details.get('lifnr'),
                    vendor_id_type=invoice_data.get('vendor_id_type'),
                    po_count=po_count,
                    po_auto_assigned=po_auto_assigned,
                    po_list=po_list,
                    trace_id=invoice_data.get('trace_id')
                )
                logger.info(f"✅ FTP invoice recorded in FTP_INVOICES: {bts_no}")
                logger.info(f"   - File size: {file_size_kb:.2f} KB")
                logger.info(f"   - Processing time: {processing_duration_ms} ms")
                logger.info(f"   - OCR Model: {ocr_model}")
            except Exception as ftp_error:
                logger.warning(f"⚠️  Failed to record FTP invoice: {str(ftp_error)}")

            self.close_db()

            # Return dictionary with all key information
            return {
                "bts_no": bts_no,
                "vendor_code": vendor_code,
                "vendor_name": vendor_details.get('name'),
                "entry_type": entry_type,
                "lifnr": vendor_details.get('lifnr'),
                "s3_url": s3_url,
                "steps_completed": 9,
                "po_count": po_count,
                "po_auto_assigned": po_auto_assigned,
                "po_list": po_list,
                "vendor_id_type": invoice_data.get('vendor_id_type')
            }

        except Exception as e:
            logger.error(f"❌ UNEXPECTED ERROR: {str(e)}")
            self.close_db()
            return None
