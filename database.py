"""
Database operations for cwc-ocr-ftp
Connects to CWCBTS (same database as BTS_Backend)
"""

import pyodbc
import logging
from datetime import datetime
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

class Database:
    """Database operations for invoice processing"""

    def __init__(self, connection_string: str):
        self.connection_string = connection_string
        self.connection = None
        self.connect()

    def connect(self) -> bool:
        """Establish database connection"""
        try:
            self.connection = pyodbc.connect(self.connection_string)
            logger.info("✅ Database connected")
            return True
        except pyodbc.Error as e:
            logger.error(f"❌ Database connection failed: {str(e)}")
            return False

    def ensure_connection(self) -> bool:
        """Ensure connection is active"""
        try:
            if self.connection:
                cursor = self.connection.cursor()
                cursor.execute("SELECT 1")
                cursor.close()
                return True
        except:
            pass
        return self.connect()

    def close(self):
        """Close database connection"""
        if self.connection:
            self.connection.close()
            logger.info("✅ Database connection closed")

    # ============================================
    # INVOICE OPERATIONS
    # ============================================

    def get_next_bts_no(self) -> str:
        """Get next BTS_NO (10-digit zero-padded)"""
        try:
            self.ensure_connection()
            cursor = self.connection.cursor()
            cursor.execute("SELECT MAX(BTS_NO) FROM invoice_entries")
            result = cursor.fetchone()
            cursor.close()

            if result and result[0]:
                max_bts = int(result[0])
                next_bts = max_bts + 1
            else:
                next_bts = 1000000001

            return f"{next_bts:010d}"
        except Exception as e:
            logger.error(f"Error getting next BTS_NO: {str(e)}")
            raise

    def invoice_exists(self, bill_no: str) -> bool:
        """Check if invoice already exists by bill_No"""
        try:
            self.ensure_connection()
            cursor = self.connection.cursor()
            cursor.execute("SELECT COUNT(*) FROM invoice_entries WHERE bill_No = ?", (bill_no,))
            count = cursor.fetchone()[0]
            cursor.close()
            return count > 0
        except Exception as e:
            logger.error(f"Error checking invoice: {str(e)}")
            return False

    def insert_invoice(
        self,
        bts_no: str,
        bill_no: str,
        vendor_code: str,
        vendor_name: str,
        invoice_amount: float,
        invoice_date: str,
        po_contract: Optional[str] = None,
        invoice_location: Optional[str] = None,
        division_name: Optional[str] = None,
        pending_with: Optional[str] = None,
        created_by: Optional[str] = None,
        entry_type: str = "MM",
        gross_amount: Optional[float] = None,
        total_tax: float = 0.0
    ) -> bool:
        """Insert invoice into invoice_entries table"""
        try:
            self.ensure_connection()
            cursor = self.connection.cursor()

            if gross_amount is None:
                gross_amount = invoice_amount - total_tax

            org_type = "10" if invoice_location == "1000" else "15"

            sql = """
            INSERT INTO invoice_entries (
                BTS_NO, STATUS, GROSS_AMOUNT, GEM_OPTION, BILL_TYPE, BILL_CATEGORY,
                PROCUREMENT_TYPE, Remarks, PENDING_WITH, BTS_ENTRY_DATE, bill_No,
                CHALLAN_NO, BILL_DATE, ADVANCE_ADJ, TOTAL_TAX, PO_CONTRACT, VENDOR_CODE,
                INVOICE_LOCATION, DIVISION_NAME, GEM_TYPE, BILL_AMOUNT, NET_PAYABLE,
                CREATED_BY, RESPONSIBLE_PERSON, ENTRY_TYPE, VENDOR_NAME, ORG_TYPE
            ) VALUES (
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?
            )
            """

            values = (
                bts_no, "Invoice Submitted", str(gross_amount), "ocr", "first_bill", "bill",
                "M", bill_no, pending_with, datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                bill_no, bill_no, invoice_date, "0", str(total_tax), po_contract,
                vendor_code, invoice_location, division_name, "OCR", str(invoice_amount),
                str(invoice_amount), created_by, pending_with, entry_type, vendor_name, org_type
            )

            cursor.execute(sql, values)
            self.connection.commit()
            cursor.close()

            logger.info(f"✅ Inserted invoice with BTS_NO: {bts_no}")
            return True

        except Exception as e:
            logger.error(f"Error inserting invoice: {str(e)}")
            if self.connection:
                self.connection.rollback()
            raise

    # ============================================
    # VENDOR OPERATIONS
    # ============================================

    def get_vendor_by_code(self, vendor_code: str) -> Optional[Dict]:
        """Get vendor from users table"""
        try:
            self.ensure_connection()
            cursor = self.connection.cursor()

            vendor_code_formatted = vendor_code.zfill(10)
            vendor_code_raw = str(int(vendor_code))

            cursor.execute(
                "SELECT ID, VENDOR_CODE, USERNAME, ROLE, PHONE, ACTIVE FROM users WHERE VENDOR_CODE = ? OR VENDOR_CODE = ?",
                (vendor_code_formatted, vendor_code_raw)
            )

            result = cursor.fetchone()
            cursor.close()

            if result:
                return {
                    'id': result[0],
                    'vendor_code': result[1],
                    'username': result[2],
                    'role': result[3],
                    'phone': result[4],
                    'active': result[5]
                }
            return None
        except Exception as e:
            logger.error(f"Error fetching vendor: {str(e)}")
            return None

    def insert_or_update_vendor(
        self,
        vendor_code: str,
        vendor_name: str,
        phone: Optional[str] = None,
        role: str = "3"
    ) -> bool:
        """Insert new vendor or update existing in users table"""
        try:
            self.ensure_connection()
            cursor = self.connection.cursor()

            vendor_code_formatted = vendor_code.zfill(10)

            cursor.execute("SELECT ID FROM users WHERE VENDOR_CODE = ?", (vendor_code_formatted,))
            existing = cursor.fetchone()

            if existing:
                cursor.execute(
                    "UPDATE users SET USERNAME = ?, PHONE = ?, ACTIVE = '1' WHERE VENDOR_CODE = ?",
                    (vendor_name, phone, vendor_code_formatted)
                )
                logger.info(f"✅ Updated vendor: {vendor_code_formatted}")
            else:
                from werkzeug.security import generate_password_hash
                hashed_pwd = generate_password_hash("Default@123")

                cursor.execute("SELECT ISNULL(MAX(ID), 0) + 1 FROM users")
                next_id = cursor.fetchone()[0]

                cursor.execute(
                    "INSERT INTO users (ID, VENDOR_CODE, USERNAME, ROLE, PASSWORD, PHONE, ACTIVE) VALUES (?, ?, ?, ?, ?, ?, '1')",
                    (next_id, vendor_code_formatted, vendor_name, role, hashed_pwd, phone)
                )
                logger.info(f"✅ Inserted new vendor: {vendor_code_formatted}")

            self.connection.commit()
            cursor.close()
            return True

        except Exception as e:
            logger.error(f"Error inserting/updating vendor: {str(e)}")
            if self.connection:
                self.connection.rollback()
            return False

    # ============================================
    # DOCUMENT OPERATIONS
    # ============================================

    def insert_document(
        self,
        bts_no: str,
        file_name: str,
        mime_type: str,
        s3_url: str,
        file_type: str = "Inv"
    ) -> bool:
        """Insert document metadata into ZBTS_M_DOCUMENTS"""
        try:
            self.ensure_connection()
            cursor = self.connection.cursor()

            sql = """
            INSERT INTO ZBTS_M_DOCUMENTS (
                BTS_NO, FILE_NAME, MIME_TYPE, INVOICE_FILE, FILE_TYPE
            ) VALUES (?, ?, ?, ?, ?)
            """

            cursor.execute(sql, (bts_no, file_name, mime_type, s3_url, file_type))
            self.connection.commit()
            cursor.close()

            logger.info(f"✅ Inserted document metadata for BTS_NO: {bts_no}")
            return True

        except Exception as e:
            logger.error(f"Error inserting document: {str(e)}")
            if self.connection:
                self.connection.rollback()
            return False

    # ============================================
    # PAYMENT OPERATIONS
    # ============================================

    def insert_payment_transaction(
        self,
        bts_no: str,
        gem_invoice_no: str,
        bill_no: Optional[str] = None,
        transaction_id: Optional[str] = None
    ) -> bool:
        """Insert record into GemPaymentTransactions table"""
        try:
            self.ensure_connection()
            cursor = self.connection.cursor()

            sql = """
            INSERT INTO GemPaymentTransactions (
                btsNo, gemInvoiceNo, billNo, transactionID, status, gemPostingFlag
            ) VALUES (?, ?, ?, ?, 'Pending', '0')
            """

            cursor.execute(sql, (bts_no, gem_invoice_no, bill_no, transaction_id))
            self.connection.commit()
            cursor.close()

            logger.info(f"✅ Inserted payment transaction for BTS_NO: {bts_no}")
            return True

        except Exception as e:
            logger.error(f"Error inserting payment transaction: {str(e)}")
            if self.connection:
                self.connection.rollback()
            return False

    # ============================================
    # LOOKUP OPERATIONS
    # ============================================

    def get_assigned_user_by_consignee(self, consignee_id: str) -> Optional[Dict]:
        """Get assigned user email from BTS_M_GEM_WO_PO"""
        try:
            self.ensure_connection()
            cursor = self.connection.cursor()

            cursor.execute(
                "SELECT assigned_user, assigned_email FROM BTS_M_GEM_WO_PO WHERE consignee_userId = ?",
                (consignee_id,)
            )

            result = cursor.fetchone()
            cursor.close()

            if result:
                return {
                    'assigned_user': result[0],
                    'assigned_email': result[1]
                }

            return None
        except Exception as e:
            logger.error(f"Error fetching assigned user: {str(e)}")
            return None
