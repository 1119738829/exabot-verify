# SheerID Teacher Verification Configuration

# SheerID API settings
PROGRAM_ID = '68d47554aa292d20b9bec8f7'
# Can be overridden with SHEERID_PROGRAM_ID_K12 (env) or /setprogram (live, no restart)
SHEERID_BASE_URL = 'https://services.sheerid.com'
MY_SHEERID_URL = 'https://my.sheerid.com'

# File size limit
MAX_FILE_SIZE = 1 * 1024 * 1024  # 1MB

# Schools configuration (High Schools)
SCHOOLS = {
    '3995910': {
        'id': 3995910,
        'idExtended': '3995910',
        'name': 'Springfield High School (Springfield, OR)',
        'country': 'US',
        'type': 'HIGH_SCHOOL'
    },
    '3995271': {
        'id': 3995271,
        'idExtended': '3995271',
        'name': 'Springfield High School (Springfield, OH)',
        'country': 'US',
        'type': 'HIGH_SCHOOL'
    },
    '3992142': {
        'id': 3992142,
        'idExtended': '3992142',
        'name': 'Springfield High School (Springfield, IL)',
        'country': 'US',
        'type': 'HIGH_SCHOOL'
    },
    '3996208': {
        'id': 3996208,
        'idExtended': '3996208',
        'name': 'Springfield High School (Springfield, PA)',
        'country': 'US',
        'type': 'HIGH_SCHOOL'
    },
    '4015002': {
        'id': 4015002,
        'idExtended': '4015002',
        'name': 'Springfield High School (Springfield, TN)',
        'country': 'US',
        'type': 'HIGH_SCHOOL'
    },
    '4015001': {
        'id': 4015001,
        'idExtended': '4015001',
        'name': 'Springfield High School (Springfield, VT)',
        'country': 'US',
        'type': 'HIGH_SCHOOL'
    },
    '4014999': {
        'id': 4014999,
        'idExtended': '4014999',
        'name': 'Springfield High School (Springfield, LA)',
        'country': 'US',
        'type': 'HIGH_SCHOOL'
    },
    
}

# Default school
DEFAULT_SCHOOL_ID = '3995910'

# CAPTCHA settings (for SheerID 2026 update)
# NOTE: the effective values now come from the global .env configuration
# (CAPTCHA_SERVICE / CAPTCHA_API_KEY / CAPSOLVER_API_KEY / SHEERID_CAPTCHA_SITEKEY)
# and can be overridden per platform - see utils/captcha_solver.py
CAPTCHA_SERVICE = ''
CAPTCHA_API_KEY = ''
CAPTCHA_SOLVE_TIMEOUT = 120
SHEERID_CAPTCHA_SITEKEY = ''
SHEERID_CAPTCHA_PAGE_URL = 'https://services.sheerid.com/verify/'


