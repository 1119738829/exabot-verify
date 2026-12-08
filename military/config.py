# SheerID Military Verification Configuration - ChatGPT Military

# SheerID API settings
PROGRAM_ID = '68d47554aa292d20b9bec8f7'  # Update this to the actual ChatGPT Military program ID
# Can be overridden with SHEERID_PROGRAM_ID_MILITARY (env) or /setprogram (live, no restart)
SHEERID_BASE_URL = 'https://services.sheerid.com'
MY_SHEERID_URL = 'https://my.sheerid.com'

# File size limit
MAX_FILE_SIZE = 1 * 1024 * 1024  # 1MB

# Military organization IDs (from SheerID)
MILITARY_ORGANIZATIONS = {
    '4070': {
        'id': 4070,
        'idExtended': '4070',
        'name': 'Army',
        'country': 'US',
        'type': 'MILITARY',
        'latitude': 39.7837304,
        'longitude': -100.445882,
    },
    '4073': {
        'id': 4073,
        'idExtended': '4073',
        'name': 'Air Force',
        'country': 'US',
        'type': 'MILITARY',
        'latitude': 39.7837304,
        'longitude': -100.445882,
    },
    '4072': {
        'id': 4072,
        'idExtended': '4072',
        'name': 'Navy',
        'country': 'US',
        'type': 'MILITARY',
        'latitude': 39.7837304,
        'longitude': -100.445882,
    },
    '4071': {
        'id': 4071,
        'idExtended': '4071',
        'name': 'Marine Corps',
        'country': 'US',
        'type': 'MILITARY',
        'latitude': 39.7837304,
        'longitude': -100.445882,
    },
    '4074': {
        'id': 4074,
        'idExtended': '4074',
        'name': 'Coast Guard',
        'country': 'US',
        'type': 'MILITARY',
        'latitude': 39.7837304,
        'longitude': -100.445882,
    },
    '4544268': {
        'id': 4544268,
        'idExtended': '4544268',
        'name': 'Space Force',
        'country': 'US',
        'type': 'MILITARY',
        'latitude': 39.7837304,
        'longitude': -100.445882,
    },
}

# Default military branch
DEFAULT_ORG_ID = '4070'

# Military status options
MILITARY_STATUS_OPTIONS = ['VETERAN', 'ACTIVE_DUTY', 'RETIRED']

# CAPTCHA settings (for SheerID 2026 update)
# NOTE: the effective values now come from the global .env configuration
# (CAPTCHA_SERVICE / CAPTCHA_API_KEY / CAPSOLVER_API_KEY / SHEERID_CAPTCHA_SITEKEY)
# and can be overridden per platform - see utils/captcha_solver.py
CAPTCHA_SERVICE = ''
CAPTCHA_API_KEY = ''
CAPTCHA_SOLVE_TIMEOUT = 120
SHEERID_CAPTCHA_SITEKEY = ''
SHEERID_CAPTCHA_PAGE_URL = 'https://services.sheerid.com/verify/'
