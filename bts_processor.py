"""
BTS Invoice Processing Orchestrator
8-step flow: OCR → Vendor Lookup → SAP Enrichment → Database → S3 → Email → Payments
"""

import logging
from pathlib import Path
from typing import Dict, Optional

from database import Database
from sap_service import SAPService
from aws_s3 import S3Service
from email_service import EmailService

logger = logging.getLogger(__name__)


class BTSInvoiceProcessor:
    """Main orchestrator for 8-step BTS invoice processing"""

    def __init__(
        self,
        db: Database,
        sap: SAPService,
        s3: S3Service,
        email: EmailService
    ):
        self.db = db
        self.sap = sap
        self.s3 = s3
        self.email = email

    def process_invoice(self, file_path: str, ocr_data: Dict) -> Dict:
        """
        Process invoice through complete 6-step flow

        Flow:
        1. Extract data from OCR (already done)
        2. Single SAP call: Vendor lookup via GST/PAN (returns vendor code + details + PO)
        3. Generate BTS_NO and Insert into database
        4. Insert/update vendor in users table
        5. Upload document to S3
        6. Send notifications if needed + Payment tracking
        """

        try:
            logger.info(f"🚀 Starting BTS invoice processing: {file_path}")

            # ============================================
            # STEP 1: Data extraction (already done)
            # ============================================
            logger.info("📄 Step 1: OCR data extracted")

            invoice_number = ocr_data.get('invoiceNumber')
            if not invoice_number:
                raise Exception("Invoice number not found in OCR data")

            # ============================================
            # STEP 2: Lookup vendor details via GST/PAN
            # (Single SAP call returns vendor code + details + PO)
            # ============================================
            gst_number=ocr_data.get('vendorGST')
            pan_number=ocr_data.get('vendorPAN')
            logger.info(f"🔍 Step 2-4: Lookup vendor via GST/PAN (single SAP call) fetched GST={gst_number} | PAN={pan_number}")
            vendor_details = self.sap.get_vendor_details_by_gst_or_pan(
                gst_number=gst_number,
                pan_number=pan_number
            )

            if not vendor_details:
                raise Exception(
                    f"Vendor not found in SAP for GST: {ocr_data.get('vendorGST')}, "
                    f"PAN: {ocr_data.get('vendorPAN')}"
                )

            vendor_code = vendor_details.get('lifnr')
            po_contract = vendor_details.get('ebeln')
            entry_type = "MM" if po_contract else "FI"

            logger.info(f"✅ Vendor found: {vendor_code} ({vendor_details.get('name')})")
            logger.info(f"✅ Entry Type: {entry_type} (PO: {po_contract})")

            # ============================================
            # STEP 3: Generate BTS_NO and Insert Invoice
            # ============================================
            logger.info("💾 Step 3: Insert into database...")
            bts_no = self.db.get_next_bts_no()

            # Check for duplicate
            if self.db.invoice_exists(invoice_number):
                raise Exception(f"Invoice already exists: {invoice_number}")

            # Calculate tax
            total_tax = self._calculate_total_tax(ocr_data)

            # Insert invoice
            insert_success = self.db.insert_invoice(
                bts_no=bts_no,
                bill_no=invoice_number,
                vendor_code=vendor_code,
                vendor_name=vendor_details.get('name', 'Unknown'),
                invoice_amount=float(ocr_data.get('invoiceAmount', 0)),
                invoice_date=ocr_data.get('invoiceDate'),
                po_contract=po_contract,
                invoice_location=vendor_details.get('zinitPlant'),
                division_name=vendor_details.get('ekgrp'),
                pending_with=vendor_details.get('uname'),
                created_by=vendor_details.get('ernam'),
                entry_type=entry_type,
                gross_amount=float(ocr_data.get('invoiceAmount', 0)) - total_tax,
                total_tax=total_tax
            )

            if not insert_success:
                raise Exception("Failed to insert invoice into database")
            logger.info(f"✅ Inserted invoice with BTS_NO: {bts_no}")

            # ============================================
            # STEP 4: Insert/Update Vendor in Users Table
            # ============================================
            logger.info("👥 Step 4: Insert/update vendor in users table...")
            self.db.insert_or_update_vendor(
                vendor_code=vendor_code,
                vendor_name=vendor_details.get('name', 'Unknown'),
                phone=vendor_details.get('phone')
            )
            logger.info(f"✅ Vendor record updated")

            # ============================================
            # STEP 5: Upload Document to S3
            # ============================================
            logger.info("☁️ Step 5: Upload document to S3...")
            s3_url = None
            try:
                with open(file_path, 'rb') as f:
                    file_content = f.read()

                file_name = Path(file_path).name
                s3_key = f"BTS/{bts_no}/{bts_no}_invoice_{Path(file_path).stem}.pdf"

                s3_url = self.s3.upload_file(file_content, s3_key)

                if not s3_url:
                    logger.warning("⚠️  S3 upload failed, continuing without S3 URL")
                else:
                    logger.info(f"✅ Uploaded to S3: {s3_url}")

                    # Insert document metadata
                    self.db.insert_document(
                        bts_no=bts_no,
                        file_name=file_name,
                        mime_type='application/pdf',
                        s3_url=s3_url,
                        file_type='Inv'
                    )

            except Exception as e:
                logger.warning(f"⚠️  Document upload failed: {str(e)}")
                s3_url = None

            # ============================================
            # STEP 6: Send Notifications (if FI type)
            # ============================================
            logger.info("📧 Step 6: Send notifications...")
            if entry_type == "FI":  # No PO found
                self._send_approval_notification(
                    bts_no=bts_no,
                    vendor_code=vendor_code,
                    vendor_name=vendor_details.get('name', 'Unknown'),
                    ocr_data=ocr_data
                )
            else:
                logger.info("✅ No notification needed (MM type with PO)")

            # ============================================
            # Insert Payment Transaction Record
            # ============================================
            logger.info("💳 Inserting payment transaction record...")
            self.db.insert_payment_transaction(
                bts_no=bts_no,
                gem_invoice_no=invoice_number,
                bill_no=invoice_number,
                transaction_id=invoice_number
            )
            logger.info(f"✅ Payment transaction created")

            # ============================================
            # SUCCESS
            # ============================================
            return {
                'status': 'SUCCESS',
                'bts_no': bts_no,
                'invoice_number': invoice_number,
                'vendor_code': vendor_code,
                'vendor_name': vendor_details.get('name', 'Unknown'),
                'entry_type': entry_type,
                's3_url': s3_url,
                'message': f'Invoice processed successfully. BTS No: {bts_no}, Entry Type: {entry_type}'
            }

        except Exception as e:
            logger.error(f"❌ Error processing invoice: {str(e)}")
            return {
                'status': 'FAILED',
                'file': file_path,
                'error': str(e),
                'message': f'Failed to process invoice: {str(e)}'
            }

    # ============================================
    # HELPER METHODS
    # ============================================

    def _calculate_total_tax(self, ocr_data: Dict) -> float:
        """Calculate total tax from line items"""
        total_tax = 0.0

        for item in ocr_data.get('lineItems', []):
            try:
                sgst = float(item.get('sgst_amount', 0) or 0)
                cgst = float(item.get('cgst_amount', 0) or 0)
                igst = float(item.get('igst_amount', 0) or 0)
                utgst = float(item.get('utgst_amount', 0) or 0)
                total_tax += sgst + cgst + igst + utgst
            except (ValueError, TypeError):
                continue

        return total_tax

    def _send_approval_notification(
        self,
        bts_no: str,
        vendor_code: str,
        vendor_name: str,
        ocr_data: Dict
    ):
        """Send approval notification for FI type invoices (no PO)"""
        try:
            # Get assigned user email from BTS_M_GEM_WO_PO
            consignee_id = ocr_data.get('consigneeUserId')

            if consignee_id:
                assigned_user = self.db.get_assigned_user_by_consignee(consignee_id)

                if assigned_user and assigned_user.get('assigned_email'):
                    # Prepare email
                    html_content = EmailService.prepare_invoice_notification_html(
                        bts_no=bts_no,
                        vendor_name=vendor_name,
                        invoice_number=ocr_data.get('invoiceNumber', 'N/A'),
                        invoice_date=ocr_data.get('invoiceDate', 'N/A'),
                        invoice_amount=ocr_data.get('invoiceAmount', '0')
                    )

                    # Send email
                    success = self.email.send_email(
                        to_email=assigned_user['assigned_email'],
                        subject=f"Invoice Submitted - BTS No {bts_no}",
                        html_content=html_content
                    )

                    if success:
                        logger.info(f"✅ Notification sent to {assigned_user['assigned_email']}")
                    else:
                        logger.warning(f"⚠️  Failed to send notification")
                else:
                    logger.warning(f"⚠️  No assigned email found for consignee: {consignee_id}")
            else:
                logger.warning(f"⚠️  No consignee ID in OCR data")

        except Exception as e:
            logger.error(f"Error sending notification: {str(e)}")
