#!/usr/bin/env python3
"""
Debug script to test if logging is working properly.
Run this to verify logs are being output to console.
"""

import sys
import os
import logging
from dotenv import load_dotenv

# Load environment variables
load_dotenv()

print("\n" + "="*80)
print("🔍 LOGGING DEBUG TEST")
print("="*80 + "\n")

# Check environment
print("📋 ENVIRONMENT CHECK:")
print(f"   LOG_STDOUT: {os.getenv('LOG_STDOUT')}")
print(f"   CLOUD_LOGS_ENABLED: {os.getenv('CLOUD_LOGS_ENABLED')}")
print()

# Configure Python logging
print("📝 Configuring Python logging...")
logging.basicConfig(
    level=logging.DEBUG,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    stream=sys.stdout,
    force=True
)
print("✅ Python logging configured\n")

# Test 1: Basic Python logging
print("─" * 80)
print("TEST 1: Python Built-in Logging")
print("─" * 80)
logger = logging.getLogger("test-python-logging")
logger.info("✅ This should appear in console")
logger.debug("✅ This is a debug message")
logger.warning("✅ This is a warning message")
logger.error("❌ This is an error message")
print()

# Test 2: cwc_logging
print("─" * 80)
print("TEST 2: CWC Structured Logging")
print("─" * 80)
try:
    from cwc_logging import get_logger

    cwc_log = get_logger("test-cwc-logging")
    print("✅ cwc_logging imported successfully\n")

    print("Testing cwc_logging.info()...")
    cwc_log.info("✅ CWC Info message")

    print("Testing cwc_logging.error()...")
    cwc_log.error("❌ CWC Error message")

    print("\n✅ CWC logging works!")

except Exception as e:
    print(f"❌ Error importing cwc_logging: {e}")

print()

# Test 3: SAP Service logging
print("─" * 80)
print("TEST 3: SAP Service Logging (Quick Test)")
print("─" * 80)
try:
    print("Importing SAP service...")
    from sap_service import SAPService
    print("✅ SAP service imported\n")

    print("Creating SAP service instance...")
    sap = SAPService(
        base_url=os.getenv("SAP_BASE_URL", "https://test.example.com"),
        username=os.getenv("SAP_USER", "testuser"),
        password=os.getenv("SAP_PASSWORD", "testpass"),
        client_id=os.getenv("SAP_CLIENT_ID", "120"),
        timeout=5,  # Short timeout for testing
        retries=1   # Only 1 retry
    )
    print("✅ SAP service created\n")

    print("Making test vendor lookup (will fail but shows logging)...")
    result = sap.get_vendor_details_by_gst_or_pan(gst_number="18AAPFU1234F1Z0")
    print(f"\nResult: {result}")

except Exception as e:
    print(f"⚠️ Error during SAP test (expected): {type(e).__name__}")
    print(f"   This is normal - we're just testing logging, not actual SAP connection\n")

print()
print("="*80)
print("✅ LOGGING TEST COMPLETE")
print("="*80)
print("""
What to look for:
✅ TEST 1: You should see Python logging messages (info, debug, warning, error)
✅ TEST 2: You should see CWC structured logging (JSON format)
✅ TEST 3: You should see SAP request/response logs with detailed information

If you see all of these, logging is working correctly!
If not, check:
  1. LOG_STDOUT=true in .env
  2. Python logging configuration
  3. CWC logging setup

""")
