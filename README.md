# SheerID Auto Verification Telegram Bot

![Stars](https://img.shields.io/github/stars/ExaBot/ExaBot-verify?style=social)
![Forks](https://img.shields.io/github/forks/ExaBot/ExaBot-verify?style=social)
![Issues](https://img.shields.io/github/issues/ExaBot/ExaBot-verify)
![License](https://img.shields.io/github/license/ExaBot/ExaBot-verify)
![Version](https://img.shields.io/badge/version-2.0.0-blue)
![Python](https://img.shields.io/badge/python-3.11+-blue)

> 🤖 Telegram bot for automated SheerID student/teacher verification
>
> Improved based on [@ExaVBot](https://t.me/ExaVBot) GGBond's legacy code

---

## 📋 Project Overview

A Python-based Telegram bot that automates SheerID student/teacher identity verification across multiple platforms. The bot automatically generates identity information, creates verification documents, and submits them to the SheerID platform, greatly simplifying the verification process.

### 🎯 Supported Verification Services

| Command | Service | Type | Status |
|---------|---------|------|--------|
| `/verify` | Gemini One Pro | Teacher Verification | ✅ Complete |
| `/verify2` | ChatGPT Teacher K12 | Teacher Verification | ✅ Complete |
| `/verify3` | Spotify Student | Student Verification | ✅ Complete |
| `/verify4` | Bolt.new Teacher | Teacher Verification | ✅ Complete |
| `/verify5` | YouTube Premium Student | Student Verification | ✅ Complete |
| `/verify6` | ChatGPT Military | Military Verification | ✅ Complete |

> **⚠️ Important**: Module `programId` values may be updated periodically. Please check and update the corresponding module's `config.py` before use. See the "Configuration" section below.

### ✨ Core Features

- 🚀 **Automated Flow**: One-click information generation, document creation, and verification submission
- 🎨 **Smart Generation**: Automatically generates student/teacher ID card PNG images
- 💰 **Credit System**: Check-in, invite, and card key redemption for earning credits
- 🔐 **Secure & Reliable**: MySQL database with environment variable configuration
- ⚡ **Concurrency Control**: Smart management of concurrent requests for stability
- 👥 **Management Features**: Complete user management and credit management system
- 🔐 **CAPTCHA Support**: Manual token or automatic solving (2captcha) for SheerID 2026 API
- 🔄 **Graceful Shutdown**: Clean shutdown on SIGINT/SIGTERM signals
- 📊 **Connection Pooling**: MySQL connection pool for better performance
- 🧩 **Modular Design**: Shared base class for all verification modules

### 🆕 What's New in v2.0.0

- Updated all dependencies to latest stable versions (2026)
- Fixed compatibility issues with python-telegram-bot 21.x
- Fixed httpx and Playwright compatibility
- Added CAPTCHA auto-solving fallback (2captcha support)
- Added ChatGPT Military verification module (/verify6)
- Improved error handling and resource management
- Added context manager support for all verifier classes
- Enhanced security with sensitive data masking in logs
- Project renamed from tgbot-verify to ExaBot-verify

### 🐞 What's New in v2.0.1 (bug fixes & hardening)

- Fixed a `NameError` that crashed every standard verification flow (/verify, /verify2, /verify3, /verify5) when recording the result
- Fixed credit accounting: failed balance deductions and duplicate daily check-ins no longer report success (prevents free verifications)
- Blocked self-referral credit farming via `/start <own_user_id>`
- Verifier HTTP clients are now always closed after use (no leaked connections)
- Safer profile updates and broadcast status reporting; DB helpers used instead of raw connections
- `config` is now importable without `BOT_TOKEN` (tests, CLIs); the bot validates it at startup
- Added a regression test suite (`tests/`)

---

## 🛠️ Tech Stack

- **Language**: Python 3.11+
- **Bot Framework**: python-telegram-bot 21.4
- **Database**: MySQL 5.7+
- **Browser Automation**: Playwright
- **HTTP Client**: httpx
- **Image Processing**: Pillow, reportlab, xhtml2pdf
- **Environment Management**: python-dotenv

---

## 🚀 Quick Start

### 1. Clone the Project

```bash
git clone https://github.com/hleliofficiel/ExaBot-verify.git
cd ExaBot-verify
```

### 2. Install Dependencies

```bash
pip install -r requirements.txt
playwright install chromium
```

### 3. Configure Environment Variables

Copy `env.example` to `.env` and fill in the configuration:

```env
BOT_TOKEN=your_bot_token_here
CHANNEL_USERNAME=your_channel
CHANNEL_URL=https://t.me/your_channel
ADMIN_USER_ID=your_admin_id

MYSQL_HOST=localhost
MYSQL_PORT=3306
MYSQL_USER=root
MYSQL_PASSWORD=your_password
MYSQL_DATABASE=exabot_verify
```

### 4. Start the Bot

```bash
python bot.py
```

### 5. Run the Tests (optional)

The test suite runs without a database or Telegram account:

```bash
python -m unittest discover -s tests -t . -v
```

---

## 🐳 Docker Deployment

```bash
cp env.example .env
nano .env
docker-compose up -d
docker-compose logs -f
```

`docker-compose up` starts both the bot and a MySQL 8 container (data is kept in
the `mysql_data` volume). Make sure `.env` defines `BOT_TOKEN`, `ADMIN_USER_ID`
and `MYSQL_PASSWORD`; optionally set `MYSQL_ROOT_PASSWORD` for the database
container. To use an external MySQL server instead, remove the `db` service and
set `MYSQL_HOST` in `.env` to your database host.

Manual build:

```bash
docker build -t exabot-verify .
docker run -d --name exabot-verify --env-file .env -v $(pwd)/logs:/app/logs exabot-verify
```

---

## 📖 Usage Instructions

### User Commands

```
/start              # Start using (register)
/about              # Learn about bot features
/balance            # Check credit balance
/qd                 # Daily check-in (+1 credit)
/invite             # Generate invite link (+2 credits per person)
/use <card key>     # Redeem a card key for credits
/verify <url>       # Gemini One Pro verification
/verify2 <url>      # ChatGPT Teacher K12 verification
/verify3 <url>      # Spotify Student verification
/verify4 <url>      # Bolt.new Teacher verification
/verify5 <url>      # YouTube Student Premium verification
/verify6 <url>      # ChatGPT Military verification
/getV4Code <id>     # Fetch Bolt.new verification code
/help               # View help information
```

### Admin Commands

```
/addbalance <user_id> <amount>               # Add credits to a user
/block <user_id>                             # Block a user
/white <user_id>                             # Unblock a user
/blacklist                                   # View blocked users
/genkey <key> <credits> [uses] [days]        # Generate a redeem key
/listkeys                                    # View redeem key list
/broadcast <text>                            # Broadcast message to all users
```

### Usage Flow

1. Visit the corresponding service's verification page and start the verification process
2. Copy the full URL containing `verificationId` from your browser's address bar
3. Send to the bot: `/verify3 https://services.sheerid.com/verify/xxx/?verificationId=yyy`
4. Wait for the bot to automatically process; review usually completes within a few minutes

---

## 📁 Project Structure

```
ExaBot-verify/
├── bot.py                  # Bot main entry point
├── config.py               # Global configuration
├── database_mysql.py       # MySQL database management
├── env.example             # Environment variable template
├── requirements.txt        # Python dependencies
├── Dockerfile              # Docker configuration
├── docker-compose.yml      # Docker Compose configuration
├── handlers/               # Command handlers
│   ├── user_commands.py
│   ├── admin_commands.py
│   └── verify_commands.py
├── one/                    # Gemini One Pro module
├── k12/                    # ChatGPT K12 module
├── spotify/                # Spotify Student module
├── youtube/                # YouTube Premium module
├── Boltnew/                # Bolt.new module
├── military/               # ChatGPT Military module
└── utils/                  # Utility functions
    ├── messages.py
    ├── concurrency.py
    ├── checks.py
    └── sheerid_base.py     # Shared base class for all verifiers
```

---

## ⚙️ Configuration

### Environment Variables

| Variable Name | Required | Description |
|--------------|----------|-------------|
| `BOT_TOKEN` | ✅ | Telegram Bot Token |
| `ADMIN_USER_ID` | ✅ | Admin Telegram User ID |
| `MYSQL_HOST` | ✅ | MySQL host address |
| `MYSQL_USER` | ✅ | MySQL username |
| `MYSQL_PASSWORD` | ✅ | MySQL password |
| `MYSQL_DATABASE` | ✅ | Database name |
| `CHANNEL_USERNAME` | ❌ | Channel username (default: pk_oa) |
| `CHANNEL_URL` | ❌ | Channel link |
| `MYSQL_PORT` | ❌ | MySQL port (default: 3306) |

### Updating programId

If verification keeps failing, the `programId` may have expired. Update steps:

1. Visit the corresponding service verification page, open browser developer tools (F12) → Network tab
2. Start the verification flow, look for `https://services.sheerid.com/rest/v2/verification/` requests
3. Extract the `programId` from the request and update the corresponding module's `config.py`

Files to update: `one/config.py` | `k12/config.py` | `spotify/config.py` | `youtube/config.py` | `Boltnew/config.py` | `military/config.py`

### Credit Configuration (config.py)

```python
VERIFY_COST = 1        # Credits deducted per verification
CHECKIN_REWARD = 1     # Daily check-in reward
INVITE_REWARD = 2      # Referral reward
REGISTER_REWARD = 1    # Registration bonus
```

### 🔐 CAPTCHA Token (SheerID 2026 Update)

SheerID now requires a **CAPTCHA token** (hCaptcha / Cloudflare Turnstile) for the `collectStudentPersonalInfo` step. If you receive `invalidCaptchaToken` error, you must provide a valid token.

**How to obtain the CAPTCHA token:**

1. Open the SheerID verification page in your browser (Chrome/Edge/Firefox)
2. Press **F12** to open DevTools → **Network** tab
3. Start the verification flow and solve the CAPTCHA challenge manually
4. Find the POST request to `services.sheerid.com/.../step/collectStudentPersonalInfo`
5. Look for `captchaToken` in the request body/JSON payload
6. Copy the token value

**Usage with the bot:**

```
/verify <verification_url> <captcha_token>
/verify2 <verification_url> <captcha_token>
/verify3 <verification_url> <captcha_token>
/verify4 <verification_url> <captcha_token>
/verify5 <verification_url> <captcha_token>
/verify6 <verification_url> <captcha_token>
```

If no captcha token is provided, credits will be refunded automatically on failure.

### 🤖 Automatic CAPTCHA Solving (Optional Fallback)

The bot can automatically solve CAPTCHA challenges using a third-party solving service (e.g., 2captcha). This is optional — if not configured, users must provide a manual token.

**To enable automatic CAPTCHA solving:**

1. Add these variables to your `.env` file:

```env
CAPTCHA_SERVICE=2captcha
CAPTCHA_API_KEY=your_2captcha_api_key_here
CAPTCHA_SOLVE_TIMEOUT=120
SHEERID_CAPTCHA_SITEKEY=your_sheerid_hcaptcha_sitekey_here
SHEERID_CAPTCHA_PAGE_URL=https://services.sheerid.com/verify/
```

2. Get your API key from [2captcha.com](https://2captcha.com)
3. Get the SheerID hCaptcha sitekey from the verification page DevTools

**How it works:**
- If a user provides a manual CAPTCHA token as the 2nd argument, it is used directly.
- If no manual token is provided, the bot attempts automatic solving via the configured service.
- Automatic solving typically takes 30-120 seconds.
- Credits are refunded if CAPTCHA solving fails.

---

## 🤝 Contact & Collaboration

- 📢 **Telegram Channel**: [@hleliofficiel](https://t.me/hleliofficiel)
- 📧 **Email**: 
- 🐛 **Issue Reports**: [GitHub Issues](https://github.com/hleliofficiel/ExaBot-verify/issues)

Welcome to collaborate and communicate. Please contact via the above methods if interested.

---

## 🛠️ Secondary Development

Secondary development based on this project is welcome. Please follow these rules:

- Keep the original repository address and author information
- Respect the license terms in [LICENSE](LICENSE) (ExaBot Restricted License — personal, non-commercial use; no redistribution or commercial use without prior written consent)
- Personal use is free; commercial use please optimize independently and bear corresponding responsibility

---

## 📜 License

This project is licensed under the [ExaBot Restricted License](LICENSE).

Permission is granted solely for personal, non-commercial use (copying,
modification and running it in your own environment). Redistribution,
commercial use or public sharing without prior written consent from the
author is prohibited. See the [LICENSE](LICENSE) file for the full terms.

---

## 🙏 Acknowledgments

- Thanks to [@ExaVBot](https://t.me/ExaVBot) GGBond for providing the legacy code base
- Thanks to all developers who have contributed to this project

---

## 📊 Project Statistics

[![Star History Chart](https://api.star-history.com/svg?repos=ExaBot/ExaBot-verify&type=Date)](https://star-history.com/#ExaBot/ExaBot-verify&Date)

---

<p align="center">
  <strong>⭐ If this project helps you, please give it a Star to support!</strong>
</p>

<p align="center">
  Made with ❤️ by <a href="https://github.com/hleliofficiel">ExaBot</a>
</p>

---

## ⚠️ Disclaimer & Liability

**The author makes no warranties** regarding the suitability of this
software for any purpose, and is not liable for any direct, indirect,
incidental, special, exemplary, or consequential damages, including but
not limited to loss of use, data, or profits; or business interruption,
however caused and on any theory of liability, whether in contract,
strict liability, or tort (including negligence or otherwise), arising
in any way out of the use of this software, even if advised of the
possibility of such damage.

By using this software, the user accepts full responsibility for any
misuse, legal consequences, or damages arising from its operation. The
author is not responsible for any harm resulting from the software's
use, misuse, or integration into other systems. The license prohibits
redistribution, commercial use, or public sharing of this software in
any form or medium, without prior written consent from the author.
