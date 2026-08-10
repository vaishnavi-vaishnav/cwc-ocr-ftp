"""
SAP OData service integration for cwc-ocr-ftp
Handles vendor lookup via GST/PAN and vendor details retrieval
"""

import requests
import logging
from typing import Optional, Dict
from dotenv import load_dotenv
import os

load_dotenv()

logger = logging.getLogger(__name__)


class SAPService:
    """SAP OData service integration"""

    def __init__(self, base_url: str, username: str, password: str, client_id: str, timeout: int = 30, retries: int = 3):
        self.base_url = base_url
        self.auth = (username, password)
        self.client_id = client_id
        self.timeout = timeout
        self.retries = retries
        self.vendor_service_url = os.getenv("SAP_VENDOR_SERVICE_URL")

    def _make_request(self, url: str, params: Dict = None) -> Optional[Dict]:
        """Make HTTP GET request with retries"""
        for attempt in range(self.retries):
            try:
                logger.info(f"Calling SAP: {url} (Attempt {attempt + 1}/{self.retries})")

                response = requests.get(
                    url,
                    params=params,
                    auth=self.auth,
                    headers={"Accept": "application/json"},
                    timeout=self.timeout
                )

                response.raise_for_status()
                return response.json()

            except requests.exceptions.Timeout:
                logger.warning(f"⏱️  SAP timeout (attempt {attempt + 1})")
                if attempt == self.retries - 1:
                    logger.error("❌ SAP timeout - max retries exceeded")
                    return None

            except requests.exceptions.RequestException as e:
                logger.error(f"❌ SAP request failed: {str(e)}")
                if attempt == self.retries - 1:
                    return None

        return None

    def get_vendor_details_by_gst_or_pan(self, gst_number: str = None, pan_number: str = None) -> Optional[Dict]:
        """
        Get complete vendor details from SAP using GST or PAN
        Single call returns vendor code (lifnr) + all vendor details

        Returns:
        {
            'lifnr': '1050000',
            'name': 'Vendor Name',
            'zinitPlant': '1000',
            'ekgrp': 'PL1',
            'uname': 'user_id',
            'ernam': 'creator_name',
            'gst_number': 'GST...',
            'pan_number': 'PAN...',
            'ebeln': '4500234567' (if PO exists, else None)
        }
        """
        try:
            if not gst_number and not pan_number:
                logger.error("❌ Either GST or PAN must be provided")
                return None

            # Try GST first
            if gst_number:
                logger.info(f"🔍 Looking up vendor by GST: {gst_number}")
                url = f"{self.vendor_service_url}/vendorGSTSet"
                params = {
                    "$filter": f"gst_number eq '{gst_number}'",
                    "$format": "json",
                    "sap-client": self.client_id
                }
                response = self._make_request(url, params)

                if response and 'd' in response and 'results' in response['d']:
                    results = response['d']['results']
                    if results and len(results) > 0:
                        vendor_data = results[0]
                        logger.info(f"✅ Found vendor via GST: {vendor_data.get('lifnr')}")
                        return self._parse_vendor_data(vendor_data)

            # Fallback to PAN
            if pan_number:
                logger.info(f"🔍 Looking up vendor by PAN: {pan_number}")
                url = f"{self.vendor_service_url}/vendorPANSet"
                params = {
                    "$filter": f"pan_number eq '{pan_number}'",
                    "$format": "json",
                    "sap-client": self.client_id
                }
                response = self._make_request(url, params)

                if response and 'd' in response and 'results' in response['d']:
                    results = response['d']['results']
                    if results and len(results) > 0:
                        vendor_data = results[0]
                        logger.info(f"✅ Found vendor via PAN: {vendor_data.get('lifnr')}")
                        return self._parse_vendor_data(vendor_data)

            logger.warning(f"⚠️  Vendor not found in SAP for GST: {gst_number}, PAN: {pan_number}")
            return None

        except Exception as e:
            logger.error(f"Error in get_vendor_details_by_gst_or_pan: {str(e)}")
            return None

    def _parse_vendor_data(self, vendor_data: Dict) -> Dict:
        """Parse vendor data from SAP response"""
        vendor_code = vendor_data.get('lifnr')

        # Check for PO contract
        po_contract = None
        if vendor_code:
            po_contract = self.get_po_contract(vendor_code)

        return {
            'lifnr': vendor_code,
            'name': vendor_data.get('name1') or vendor_data.get('name'),
            'zinitPlant': vendor_data.get('zinitPlant'),
            'ekgrp': vendor_data.get('ekgrp'),
            'uname': vendor_data.get('uname'),
            'ernam': vendor_data.get('ernam'),
            'zzvendortype': vendor_data.get('zzvendortype'),
            'gst_number': vendor_data.get('gst_number'),
            'pan_number': vendor_data.get('pan_number'),
            'ebeln': po_contract  # PO contract (or None if FI type)
        }

    def get_po_contract(self, vendor_code: str) -> Optional[str]:
        """Get active PO contract (ebeln) for vendor"""
        try:
            if not vendor_code:
                return None

            url = f"{self.vendor_service_url}/PO_NUMBERF4Set"

            vendor_code_normalized = str(vendor_code).zfill(10)

            params = {
                "$filter": f"lifnr eq '{vendor_code_normalized}'",
                "$format": "json",
                "sap-client": self.client_id
            }

            logger.info(f"🔍 Checking for PO contract for vendor: {vendor_code}")

            response = self._make_request(url, params)

            if not response:
                logger.info(f"⚠️  No PO found for vendor: {vendor_code} (Entry Type: FI)")
                return None

            if 'd' in response and 'results' in response['d']:
                results = response['d']['results']
                if results and len(results) > 0:
                    ebeln = results[0].get('ebeln')
                    logger.info(f"✅ Found PO contract for vendor: {ebeln} (Entry Type: MM)")
                    return ebeln

            logger.info(f"⚠️  No PO found for vendor: {vendor_code} (Entry Type: FI)")
            return None

        except Exception as e:
            logger.error(f"Error checking PO contract: {str(e)}")
            return None

    def get_vendor_code(self, gst_number: str = None, pan_number: str = None) -> Optional[str]:
        """
        Lookup vendor code using GST or PAN
        Note: Prefer get_vendor_details_by_gst_or_pan() for complete details in one call
        """
        vendor_details = self.get_vendor_details_by_gst_or_pan(gst_number, pan_number)
        if vendor_details:
            return vendor_details.get('lifnr')

        logger.error(f"❌ Vendor code not found. GST: {gst_number}, PAN: {pan_number}")
        return None
