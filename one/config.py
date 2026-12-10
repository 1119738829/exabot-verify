# SheerID Verification Configuration

# SheerID API settings
PROGRAM_ID = '67c8c14f5f17a83b745e3f82'
# Can be overridden with SHEERID_PROGRAM_ID_ONE (env) or /setprogram (live, no restart)
SHEERID_BASE_URL = 'https://services.sheerid.com'
MY_SHEERID_URL = 'https://my.sheerid.com'

# File size limit
MAX_FILE_SIZE = 1 * 1024 * 1024  # 1MB

# Schools configuration - Pennsylvania State University campuses
SCHOOLS = {
    '2565': {
        'id': 2565,
        'idExtended': '2565',
        'name': 'Pennsylvania State University-Main Campus',
        'city': 'University Park',
        'state': 'PA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'PSU.EDU',
        'latitude': 40.798214,
        'longitude': -77.85991
    },
    '651379': {
        'id': 651379,
        'idExtended': '651379',
        'name': 'Pennsylvania State University-World Campus',
        'city': 'University Park',
        'state': 'PA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'PSU.EDU',
        'latitude': 40.832783,
        'longitude': -77.84159
    },
    '8387': {
        'id': 8387,
        'idExtended': '8387',
        'name': 'Pennsylvania State University-Penn State Harrisburg',
        'city': 'Middletown',
        'state': 'PA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'PSU.EDU',
        'latitude': 40.204082,
        'longitude': -76.74168
    },
    '8382': {
        'id': 8382,
        'idExtended': '8382',
        'name': 'Pennsylvania State University-Penn State Altoona',
        'city': 'Altoona',
        'state': 'PA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'PSU.EDU',
        'latitude': 40.54092,
        'longitude': -78.40825
    },
    '8396': {
        'id': 8396,
        'idExtended': '8396',
        'name': 'Pennsylvania State University-Penn State Berks',
        'city': 'Reading',
        'state': 'PA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'PSU.EDU',
        'latitude': 40.359947,
        'longitude': -75.97615
    },
    '8379': {
        'id': 8379,
        'idExtended': '8379',
        'name': 'Pennsylvania State University-Penn State Brandywine',
        'city': 'Media',
        'state': 'PA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'PSU.EDU',
        'latitude': 39.92638,
        'longitude': -75.44698
    },
    '2560': {
        'id': 2560,
        'idExtended': '2560',
        'name': 'Pennsylvania State University-College of Medicine',
        'city': 'Hershey',
        'state': 'PA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'PSU.EDU',
        'latitude': 40.264244,
        'longitude': -76.67408
    },
    '650600': {
        'id': 650600,
        'idExtended': '650600',
        'name': 'Pennsylvania State University-Penn State Lehigh Valley',
        'city': 'Center Valley',
        'state': 'PA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'PSU.EDU',
        'latitude': 40.559208,
        'longitude': -75.402504
    },
    '8388': {
        'id': 8388,
        'idExtended': '8388',
        'name': 'Pennsylvania State University-Penn State Hazleton',
        'city': 'Hazleton',
        'state': 'PA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'PSU.EDU',
        'latitude': 40.98396,
        'longitude': -76.03106
    },
    '8394': {
        'id': 8394,
        'idExtended': '8394',
        'name': 'Pennsylvania State University-Penn State Worthington Scranton',
        'city': 'Dunmore',
        'state': 'PA',
        'country': 'US',
        'type': 'UNIVERSITY',
        'domain': 'PSU.EDU',
        'latitude': 41.440258,
        'longitude': -75.62058
    }
}

# Default school
DEFAULT_SCHOOL_ID = '2565'


def pick_school_id() -> str:
    """Return the school to submit.

    ``SHEERID_SCHOOL_ID`` wins when set. Otherwise the main campus is most
    likely, and the other Penn State campuses share the rest of the weight, so
    many runs do not send the same organization to SheerID.
    """
    import os
    import random

    forced = (os.getenv("SHEERID_SCHOOL_ID") or "").strip()
    if forced in SCHOOLS:
        return forced
    weights = [100 if school_id == DEFAULT_SCHOOL_ID else 20 for school_id in SCHOOLS]
    return random.choices(list(SCHOOLS), weights=weights, k=1)[0]


def referer_url(program_id: str, verification_id: str) -> str:
    """Return the offer URL SheerID reports as the page that sent the form.

    The UTM parameters in ``DEFAULT_UTM_PARAMS`` are part of the real offer
    page URL, so they are kept in the referer.
    """
    from urllib.parse import urlencode

    query = {"verificationId": verification_id, **DEFAULT_UTM_PARAMS}
    return f"{SHEERID_BASE_URL}/verify/{program_id}/?{urlencode(query)}"

# Default UTM tracking parameters
# Automatically appended when missing from the URL
DEFAULT_UTM_PARAMS = {
    'utm_source': 'gemini',
    'utm_medium': 'paid_media',
    'utm_campaign': 'students_pmax_bts-slap'
}

# CAPTCHA settings (for SheerID 2026 update)
# NOTE: the effective values now come from the global .env configuration
# (CAPTCHA_SERVICE / CAPTCHA_API_KEY / CAPSOLVER_API_KEY / SHEERID_CAPTCHA_SITEKEY)
# and can be overridden per platform - see utils/captcha_solver.py
CAPTCHA_SERVICE = ''
CAPTCHA_API_KEY = ''
CAPTCHA_SOLVE_TIMEOUT = 120
SHEERID_CAPTCHA_SITEKEY = ''
SHEERID_CAPTCHA_PAGE_URL = 'https://services.sheerid.com/verify/'

