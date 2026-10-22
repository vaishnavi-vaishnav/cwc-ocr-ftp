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

                logger.info(f"SUCCESS: SAP vendor lookup completed")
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
        Get complete vendor details from SAP using GST (mandatory) and PAN (optional)
        Single call returns vendor code (lifnr) + all vendor details with POs

        Args:
            gst_number: GST number (MANDATORY)
            pan_number: PAN number (optional)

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
            'ebeln': ['PO1', 'PO2'] or None (if FI type)
        }
        """
        try:
            if not gst_number:
                logger.error("❌ GST number is mandatory")
                return None

            logger.info(f"🔍 Looking up vendor by GST: {gst_number}" + (f" and PAN: {pan_number}" if pan_number else ""))

            # Build combined filter: GST (mandatory) + PAN (optional)
            pan_filter = pan_number if pan_number else ""
            # filter_expr = f"(taxNumber eq '{gst_number}' and pan eq '{pan_filter}')"
            filter_expr = f"(taxNumber eq '33AEZPM4322A1Z3' and pan eq 'AEZPM4322A')" # Multiple PO's
            # filter_expr = f"(taxNumber eq '07CKJGH7645R01Z' and pan eq '')" # Single PO -> Auto assignment
            

            

            url = f"{self.vendor_service_url}"
            params = {
                "$filter": filter_expr,
                "$expand": "navendpo",
                "$format": "json",
                "sap-client": self.client_id
            }

            logger.info(f"📤 SAP OData Query: {filter_expr}")
            response = self._make_request(url, params)

            if response and 'd' in response and 'results' in response['d']:
                results = response['d']['results']
                if results and len(results) > 0:
                    logger.info(f"Found {len(results)} vendor(s) matching GST/PAN criteria")

                    # Priority: Pick vendor with PO (MM type), skip FI type
                    # If multiple vendors, prefer the one with navendpo (has POs)
                    vendor_with_po = None
                    first_vendor = results[0]

                    for vendor in results:
                        navendpo = vendor.get('navendpo', {})
                        po_results = navendpo.get('results', []) if isinstance(navendpo, dict) else []

                        if po_results and len(po_results) > 0:
                            # This vendor has POs (MM type)
                            vendor_with_po = vendor
                            logger.info(f"✅ Found vendor with PO (MM type): {vendor.get('lifnr')} ({vendor.get('name')})")
                            break

                    # Select vendor: prefer MM type (with PO), fallback to first vendor
                    selected_vendor = vendor_with_po if vendor_with_po else first_vendor
                    vendor_code = selected_vendor.get('lifnr')
                    vendor_name = selected_vendor.get('name')

                    if not vendor_with_po:
                        logger.info(f"⚠️  No vendor with PO found, using first vendor (FI type): {vendor_code} ({vendor_name})")
                    else:
                        logger.info(f"✅ Selected vendor: {vendor_code} ({vendor_name})")

                    return self._parse_vendor_data(selected_vendor)
                else:
                    logger.warning(f"⚠️  No vendor found for GST: {gst_number}, PAN: {pan_number}")
            else:
                logger.warning(f"⚠️  SAP response empty for GST: {gst_number}")

            logger.warning(f"⚠️  Vendor not found in SAP for GST: {gst_number}, PAN: {pan_number}")
            return None

        except Exception as e:
            logger.error(f"❌ Error in get_vendor_details_by_gst_or_pan: {str(e)}")
            return None

    def _parse_vendor_data(self, vendor_data: Dict) -> Dict:
        """Parse vendor data from SAP response with navendpo expansion"""
        vendor_code = vendor_data.get('lifnr')

        # Extract PO contracts from navendpo.results array (new SAP response structure)
        po_list = None
        po_objects = None  # Full PO objects with all fields
        navendpo = vendor_data.get('navendpo', {})

        if navendpo and isinstance(navendpo, dict):
            po_results = navendpo.get('results', [])
            if po_results and isinstance(po_results, list) and len(po_results) > 0:
                # Store full PO objects (not just ebeln)
                po_objects = []
                po_ebeln_list = []

                for po in po_results:
                    if po.get('ebeln'):
                        # Store full PO object with all fields
                        po_objects.append({
                            'lifnr': po.get('lifnr'),
                            'ebeln': po.get('ebeln'),
                            'zinitPlant': po.get('zinitPlant'),
                            'ekgrp': po.get('ekgrp'),
                            'uname': po.get('uname'),
                            'ernam': po.get('ernam')
                        })
                        po_ebeln_list.append(po.get('ebeln'))

                if po_ebeln_list:
                    po_list = po_ebeln_list  # Array of ebeln for entry_type logic
                    po_objects = po_objects  # Full objects for storage

                    # Only populate first PO's details if there's a SINGLE PO
                    # For multiple POs, keep vendor-level values (will be NULL when storing)
                    if len(po_list) == 1:
                        first_po = po_results[0]
                        vendor_data['zinitPlant'] = first_po.get('zinitPlant') or vendor_data.get('zinitPlant')
                        vendor_data['ekgrp'] = first_po.get('ekgrp') or vendor_data.get('ekgrp')
                        vendor_data['ernam'] = first_po.get('ernam') or vendor_data.get('ernam')
                        logger.info(f"✅ Found 1 PO from navendpo: {po_list[0]} - Using PO details")
                    else:
                        logger.info(f"✅ Found {len(po_list)} POs from navendpo: {po_list} - Will use NULL for location/division/pending_with")
                else:
                    logger.info(f"⚠️  navendpo results found but no ebeln extracted (FI type)")
            else:
                logger.info(f"⚠️  Empty navendpo (FI type - no PO)")
        else:
            logger.info(f"⚠️  No navendpo in vendor data (FI type - no PO)")

        logger.info(f"PO Details: {po_list} (from SAP $expand=navendpo)")

        return {
            'lifnr': vendor_code,
            'name': vendor_data.get('name'),
            'zinitPlant': vendor_data.get('zinitPlant'),
            'ekgrp': vendor_data.get('ekgrp'),
            'uname': vendor_data.get('uname'),
            'ernam': vendor_data.get('ernam'),
            'zzvendortype': vendor_data.get('zzvendortype'),
            'gst_number': vendor_data.get('taxNumber'),
            'pan_number': vendor_data.get('pan'),
            'ebeln': po_list,  # PO contracts array (for entry_type logic)
            'po_objects': po_objects  # Full PO objects with all fields (for storage)
        }

    def get_po_contract(self, vendor_code: str) -> Optional[list]:
        """
        DEPRECATED: Get all active PO contracts (ebeln array) for vendor

        NOTE: PO data is now extracted directly from the first SAP API call in _parse_vendor_data().
        This method is kept as a fallback but should not be called in the normal flow.

        Returns:
            - None: No POs found (FI type)
            - ['PO1']: Single PO found (MM type, auto-assign)
            - ['PO1', 'PO2', ...]: Multiple POs found (MM type, requires user selection)
        """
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

            logger.info(f"🔍 Checking for PO contracts for vendor: {vendor_code}")

            response = self._make_request(url, params)

            if not response:
                logger.info(f"⚠️  No PO found for vendor: {vendor_code} (Entry Type: FI)")
                return None

            if 'd' in response and 'results' in response['d']:
                results = response['d']['results']
                if results and len(results) > 0:
                    # Extract all POs from results
                    po_list = [item.get('ebeln') for item in results if item.get('ebeln')]
                    po_list = list(dict.fromkeys(po_list))  # Remove duplicates while preserving order

                    if po_list:
                        if len(po_list) == 1:
                            logger.info(f"✅ Found 1 PO for vendor: {po_list[0]} (Entry Type: MM - auto-assigned)")
                        else:
                            logger.info(f"⚠️  Found {len(po_list)} POs for vendor: {po_list} (Entry Type: MM - pending selection)")
                        return po_list

            logger.info(f"⚠️  No PO found for vendor: {vendor_code} (Entry Type: FI)")
            return None

        except Exception as e:
            logger.error(f"Error checking PO contracts: {str(e)}")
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
