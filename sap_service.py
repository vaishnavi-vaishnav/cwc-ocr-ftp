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
        self.vendor_service_url = os.getenv("SAP_VENDOR_LOOKUP_URL")
        

    def _make_request(self, url: str, params: Dict = None) -> Optional[Dict]:
        """Make HTTP GET request with retries"""
        import time

        for attempt in range(self.retries):
            try:
                # Construct full URL
                full_url = url
                if params:
                    param_str = "&".join([f"{k}={v}" for k, v in params.items()])
                    full_url = f"{url}?{param_str}"

                # Log request
                logger.info(f"📤 SAP API REQUEST: {full_url}")

                # Make the request
                request_start_time = time.time()
                response = requests.get(
                    url,
                    params=params,
                    auth=self.auth,
                    headers={"Accept": "application/json"},
                    timeout=self.timeout,
                )
                request_duration = time.time() - request_start_time

                # Check for HTTP errors
                try:
                    response.raise_for_status()
                except requests.exceptions.HTTPError:
                    logger.error(f"❌ HTTP {response.status_code}: {response.text[:200]}")
                    if attempt == self.retries - 1:
                        return None
                    continue

                # Parse and log response
                response_data = response.json()
                response_str = str(response_data)[:300]
                logger.info(f"📥 SAP API RESPONSE ({response.status_code}, {request_duration:.2f}s): {response_str}")

                logger.info(f"✅ SUCCESS: SAP vendor lookup completed")
                return response_data

            except requests.exceptions.Timeout:
                logger.warning(f"⏱️  TIMEOUT (Attempt {attempt + 1}/{self.retries}): {url}")
                if attempt == self.retries - 1:
                    logger.error("❌ SAP timeout - max retries exceeded")
                    return None

            except requests.exceptions.ConnectionError as conn_err:
                logger.error(f"🔌 CONNECTION ERROR (Attempt {attempt + 1}/{self.retries}): {str(conn_err)[:100]}")
                if attempt == self.retries - 1:
                    logger.error("❌ Connection failed - max retries exceeded")
                    return None

            except requests.exceptions.RequestException as req_err:
                logger.error(f"❌ REQUEST EXCEPTION (Attempt {attempt + 1}/{self.retries}): {str(req_err)[:100]}")
                if attempt == self.retries - 1:
                    return None

            except Exception as e:
                logger.error(f"💥 UNEXPECTED ERROR (Attempt {attempt + 1}/{self.retries}): {type(e).__name__}: {str(e)[:100]}")
                if attempt == self.retries - 1:
                    return None

        logger.error(f"❌ All {self.retries} retry attempts exhausted")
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
                url = f"{self.vendor_service_url}"
                params = {
                    "$filter": f"taxNumber eq '{gst_number}'",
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
                url = f"{self.vendor_service_url}"
                params = {
                    "$filter": f"pan eq '{pan_number}'",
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
