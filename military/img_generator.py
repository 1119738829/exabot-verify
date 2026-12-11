"""PNG Military ID Generator."""
import random
from datetime import datetime

from utils.playwright_sync import run_blocking


def generate_psu_id():
    """Generate a random 9-digit ID."""
    return f"9{random.randint(10000000, 99999999)}"


def generate_military_email(first_name, last_name, branch='army'):
    """Generate a military email address."""
    domains = {
        'army': 'us.army.mil',
        'air force': 'us.af.mil',
        'navy': 'navy.mil',
        'marine corps': 'usmc.mil',
        'coast guard': 'uscg.mil',
        'space force': 'spaceforce.mil',
    }
    domain = domains.get(branch.lower(), 'us.army.mil')
    digit_count = random.choice([3, 4])
    digits = ''.join([str(random.randint(0, 9)) for _ in range(digit_count)])
    email = f"{first_name.lower()}.{last_name.lower()}{digits}@{domain}"
    return email


def generate_html(first_name, last_name, org_id='4070', org_name='Army'):
    """Generate a simple military verification HTML."""
    psu_id = generate_psu_id()
    name = f"{first_name} {last_name}"
    date = datetime.now().strftime('%m/%d/%Y, %I:%M:%S %p')

    branches = {
        '4070': 'Army',
        '4073': 'Air Force',
        '4072': 'Navy',
        '4071': 'Marine Corps',
        '4074': 'Coast Guard',
        '4544268': 'Space Force',
    }
    branch_name = branches.get(org_id, 'Army')

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Military ID Verification</title>
    <style>
        :root {{
            --military-blue: #334a6e;
            --military-gold: #c9a227;
        }}
        body {{
            font-family: "Helvetica Neue", Helvetica, Arial, sans-serif;
            background-color: #e0e0e0;
            display: flex;
            justify-content: center;
            align-items: center;
            min-height: 100vh;
            margin: 0;
        }}
        .card {{
            width: 340px;
            background: white;
            border-radius: 10px;
            box-shadow: 0 10px 30px rgba(0,0,0,0.3);
            overflow: hidden;
            border: 2px solid var(--military-blue);
        }}
        .header {{
            background: var(--military-blue);
            color: white;
            padding: 15px;
            text-align: center;
        }}
        .header h1 {{
            margin: 0;
            font-size: 20px;
            text-transform: uppercase;
            letter-spacing: 2px;
        }}
        .body {{
            padding: 20px;
            text-align: center;
        }}
        .photo {{
            width: 120px;
            height: 150px;
            background: #ddd;
            margin: 0 auto 15px;
            border-radius: 5px;
            border: 2px solid var(--military-blue);
        }}
        .name {{
            font-size: 22px;
            font-weight: bold;
            color: #333;
            margin-bottom: 5px;
        }}
        .id {{
            font-family: "Courier New", monospace;
            font-size: 14px;
            color: #666;
            margin-bottom: 10px;
        }}
        .branch {{
            font-size: 16px;
            font-weight: bold;
            color: var(--military-blue);
            text-transform: uppercase;
        }}
        .status {{
            display: inline-block;
            background: #e6fffa;
            color: #007a5e;
            padding: 4px 12px;
            border-radius: 20px;
            font-size: 12px;
            font-weight: bold;
            margin-top: 15px;
        }}
        .footer {{
            background: #f4f4f4;
            padding: 10px;
            font-size: 10px;
            color: #888;
            text-align: center;
            border-top: 1px solid #ddd;
        }}
    </style>
</head>
<body>
    <div class="card">
        <div class="header">
            <h1>US Department of Defense</h1>
        </div>
        <div class="body">
            <div class="photo">
                <div style="width:100%;height:100%;display:flex;align-items:center;justify-content:center;color:#888;font-size:11px;">Photo</div>
            </div>
            <div class="name">{name}</div>
            <div class="id">ID: {psu_id}</div>
            <div class="branch">{branch_name}</div>
            <div class="status">Active / Verified</div>
        </div>
        <div class="footer">
            Generated: {date} | For SheerID verification purposes only
        </div>
    </div>
</body>
</html>
"""
    return html


def generate_image(first_name, last_name, org_id='4070', org_name='Army'):
    """Render military ID HTML to PNG bytes using Playwright."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise Exception("Playwright is required: pip install playwright && playwright install chromium")

    def render():
        html_content = generate_html(first_name, last_name, org_id, org_name)
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                page = browser.new_page(viewport={'width': 340, 'height': 520})
                page.set_content(html_content, wait_until='load')
                page.wait_for_timeout(500)
                return page.screenshot(type='png', full_page=True)
            finally:
                browser.close()

    try:
        # The bot runs inside an asyncio loop; the sync API needs its own
        # thread there. Without a loop, it runs in place.
        return run_blocking(render)
    except Exception as e:
        raise Exception(f"Failed to generate image: {str(e)}")


if __name__ == '__main__':
    import sys
    import io

    if sys.platform == 'win32':
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

    print("Testing Military ID generation...")
    img_data = generate_image("John", "Smith", "4070", "Army")
    with open('test_military_id.png', 'wb') as f:
        f.write(img_data)
    print(f"Generated test_military_id.png ({len(img_data)} bytes)")
