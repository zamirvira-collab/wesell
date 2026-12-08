"""WE-SELL California tax helpers. Standalone module; no database changes.
County reference: https://cdtfa.ca.gov/taxes-and-fees/rates.aspx
Effective 2026-10-01. County values are NOT city/checkout rates.
Address API: https://services.maps.cdtfa.ca.gov/
Only use a verified applicable jurisdiction and provider-confirmed taxability.
"""
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from datetime import datetime, timezone
import json
import re
from urllib.parse import urlencode
from urllib.request import urlopen, Request
from urllib.error import URLError

COUNTY_REFERENCE_EFFECTIVE = '2026-10-01'
COUNTY_REFERENCE_SOURCE = 'https://cdtfa.ca.gov/taxes-and-fees/rates.aspx'
ADDRESS_LOOKUP = 'https://services.maps.cdtfa.ca.gov/api/taxrate/GetRateByAddress'
MANUAL_LOOKUP = 'https://maps.cdtfa.ca.gov/'
# Values expressed as percentages. For the five counties marked with an
# asterisk by CDTFA, the numeric value is the unincorporated-area rate only.
COUNTY_REFERENCE_PERCENT = {k: Decimal(v) for k, v in {
    'Alameda':'10.250', 'Alpine':'7.250', 'Amador':'7.750',
    'Butte':'8.250', 'Calaveras':'8.250', 'Colusa':'7.750',
    'Contra Costa':'8.750', 'Del Norte':'8.250', 'El Dorado':'7.250',
    'Fresno':'7.975', 'Glenn':'7.250', 'Humboldt':'8.750',
    'Imperial':'7.750', 'Inyo':'7.750', 'Kern':'8.250', 'Kings':'7.250',
    'Lake':'7.250', 'Lassen':'7.250', 'Los Angeles':'10.250',
    'Madera':'7.750', 'Marin':'8.250', 'Mariposa':'8.250',
    'Mendocino':'7.875', 'Merced':'7.750', 'Modoc':'7.250', 'Mono':'7.250',
    'Monterey':'8.750', 'Napa':'7.750', 'Nevada':'7.500', 'Orange':'7.750',
    'Placer':'7.250', 'Plumas':'7.250', 'Riverside':'7.750',
    'Sacramento':'7.750', 'San Benito':'8.250', 'San Bernardino':'7.750',
    'San Diego':'7.750', 'San Francisco':'8.625', 'San Joaquin':'7.750',
    'San Luis Obispo':'7.250', 'San Mateo':'9.375', 'Santa Barbara':'7.750',
    'Santa Clara':'9.750', 'Santa Cruz':'9.500', 'Shasta':'7.250',
    'Sierra':'7.250', 'Siskiyou':'7.250', 'Solano':'7.375', 'Sonoma':'9.250',
    'Stanislaus':'7.875', 'Sutter':'7.250', 'Tehama':'7.250', 'Trinity':'7.250',
    'Tulare':'7.750', 'Tuolumne':'7.250', 'Ventura':'7.250', 'Yolo':'7.250',
    'Yuba':'8.250',
}.items()}
UNINCORPORATED_ONLY = frozenset(('Del Norte','Kern','Monterey','Santa Cruz','Yuba'))
COUNTIES = tuple(sorted(COUNTY_REFERENCE_PERCENT))

class TaxLookupError(ValueError):
    pass

def parse_address_result(payload):
    """Require one high-confidence, non-ambiguous California location."""
    try:
        rows = payload['taxRateInfo']
        geo = payload['geocodeInfo']
        if len(rows) != 1 or geo.get('confidence') != 'High' or geo.get('matchCodes') != ['Good'] or geo.get('calcMethod') not in ('Rooftop', 'Parcel'):
            raise TaxLookupError('Address or tax district requires manual verification.')
        row = rows[0]
        formatted = geo['formattedAddress']
        if not re.search(r',\s*CA\s+\d{5}(?:-\d{4})?\s*$', formatted, re.I):
            raise TaxLookupError('California address could not be verified.')
        county = next((c for c in COUNTIES if c.casefold() == row['county'].casefold()), None)
        rate = Decimal(str(row['rate']))
        if county is None or not rate.is_finite() or not Decimal('0.0725') <= rate <= Decimal('0.20') or not row.get('tac'):
            raise TaxLookupError('Invalid or unsupported tax jurisdiction.')
        return {'rate_percent': rate * 100, 'county': county,
                'city': row['city'], 'jurisdiction': row['jurisdiction'],
                'tax_area_code': row['tac'], 'formatted_address': formatted,
                'source': ADDRESS_LOOKUP,
                'looked_up_at': datetime.now(timezone.utc).isoformat()}
    except (KeyError, TypeError, AttributeError, InvalidOperation, StopIteration) as exc:
        raise TaxLookupError('Tax rate response is incomplete; verify manually.') from exc

def lookup_address(address, city, zip_code, timeout=8):
    """Look up a business location, never a customer's private address by default.
    Current rates only; future/historical rental tax requires separate verification.
    No fallback to county rate when service fails or result is ambiguous.
    """
    if not isinstance(address, str) or not isinstance(city, str) or not address.strip() or not city.strip() or len(address) > 200 or len(city) > 100 or not re.fullmatch(r'\d{5}', str(zip_code)):
        raise TaxLookupError('Enter a complete street address, city and five-digit ZIP.')
    url = ADDRESS_LOOKUP + '?' + urlencode({'address': address.strip(), 'city': city.strip(), 'zip': str(zip_code)})
    try:
        with urlopen(Request(url, headers={'Accept':'application/json'}), timeout=timeout) as response:
            raw = response.read(65537)
        if len(raw) > 65536:
            raise TaxLookupError('Unexpected tax API response size.')
        result = parse_address_result(json.loads(raw, parse_float=Decimal))
        if not re.search(r'\b' + re.escape(str(zip_code)) + r'(?:-\d{4})?\s*$', result['formatted_address']):
            raise TaxLookupError('Address ZIP differs from request; verify manually.')
        return result
    except (URLError, TimeoutError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise TaxLookupError('Official lookup unavailable; verify manually before quoting tax.') from exc

def rental_tax_cents(taxable_cents, rate_percent, *, tax_mode):
    """Taxable subtotal must already exclude nontaxable items. No legal inference.
    tax_mode must be confirmed per vehicle/transaction by rental provider.
    """
    if type(taxable_cents) is not int or taxable_cents < 0:
        raise ValueError('Taxable amount must be nonnegative integer cents.')
    if tax_mode == 'provider_confirmed_nontaxable':
        return 0
    if tax_mode != 'taxable_rental_receipts':
        raise ValueError('Rental tax treatment requires provider confirmation.')
    try:
        rate = Decimal(str(rate_percent))
    except InvalidOperation as exc:
        raise ValueError('Verified tax rate required.') from exc
    if not rate.is_finite() or not Decimal('7.25') <= rate <= Decimal('20'):
        raise ValueError('Verified California tax rate required.')
    return int((Decimal(taxable_cents) * rate / 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
