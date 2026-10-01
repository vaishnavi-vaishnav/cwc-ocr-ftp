#!/usr/bin/env python3
"""Create FTP_INVOICES table in database"""

import pyodbc
import os
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

# Database connection
conn_str = (
    f"DRIVER={{ODBC Driver 18 for SQL Server}};"
    f"SERVER={os.getenv('DB_HOST', '10.1.0.34')};"
    f"DATABASE={os.getenv('DB_NAME', 'CWCBTS')};"
    f"UID={os.getenv('DB_USER', 'cwconborddev')};"
    f"PWD={os.getenv('DB_PASSWORD', 'Cwcadmin@321')};"
    f"TrustServerCertificate=yes"
)

try:
    print("Connecting to database...")
    conn = pyodbc.connect(conn_str)
    cursor = conn.cursor()

    # Check if table exists
    cursor.execute("""
    SELECT COUNT(*) FROM INFORMATION_SCHEMA.TABLES
    WHERE TABLE_NAME = 'FTP_INVOICES'
    """)

    table_exists = cursor.fetchone()[0] > 0

    if table_exists:
        print("✅ FTP_INVOICES table already exists")
        cursor.execute("SELECT COUNT(*) FROM FTP_INVOICES")
        count = cursor.fetchone()[0]
        print(f"   Current records: {count}")
    else:
        print("Creating FTP_INVOICES table...")

        create_table_sql = """
        CREATE TABLE FTP_INVOICES (
            FTP_INVOICE_ID INT PRIMARY KEY IDENTITY(1,1),
            BTS_NO NVARCHAR(10) UNIQUE NOT NULL,

            ORIGINAL_FILENAME NVARCHAR(500) NOT NULL,
            FILE_PATH NVARCHAR(500),
            FILE_SIZE_KB INT,

            UPLOAD_TIMESTAMP DATETIME2,
            PROCESSING_STATUS NVARCHAR(50),
            PROCESSING_DURATION_MS INT,

            OCR_MODEL NVARCHAR(100),
            OCR_COST_USD DECIMAL(10, 6),
            OCR_COST_INR DECIMAL(10, 6),

            SAP_VENDOR_LIFNR NVARCHAR(20),
            VENDOR_ID_TYPE NVARCHAR(10),

            PO_COUNT INT,
            PO_AUTO_ASSIGNED BIT,

            IS_DUPLICATE BIT,
            DUPLICATE_OF_BTS_NO NVARCHAR(10),

            ERROR_MESSAGE NVARCHAR(MAX),
            TRACE_ID NVARCHAR(50),
            CREATED_AT DATETIME2 DEFAULT GETDATE()
        );
        """

        cursor.execute(create_table_sql)
        conn.commit()
        print("✅ FTP_INVOICES table created successfully")

        # Create indexes
        print("Creating indexes...")
        cursor.execute("CREATE INDEX IX_FTP_BTS_NO ON FTP_INVOICES(BTS_NO);")
        cursor.execute("CREATE INDEX IX_FTP_PROCESSING_STATUS ON FTP_INVOICES(PROCESSING_STATUS);")
        cursor.execute("CREATE INDEX IX_FTP_UPLOAD_TIMESTAMP ON FTP_INVOICES(UPLOAD_TIMESTAMP);")
        conn.commit()
        print("✅ Indexes created")

    cursor.close()
    conn.close()
    print("\n✅ Database setup complete!")

except Exception as e:
    print(f"❌ Error: {str(e)}")
    import traceback
    traceback.print_exc()
