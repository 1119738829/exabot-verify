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

> **⚠️ Important**: SheerID `programId` values are updated periodically. Each platform can be
> updated independently - set `SHEERID_PROGRAM_ID_<PLATFORM>` in `.env` or use the admin
> command `/setprogram` (takes effect immediately). See "Updating programId" below.

### ✨ Core Features

- 🚀 **Automated Flow**: One-click information generation, document creation, and verification submission
- 🎨 **Smart Generation**: Automatically generates student/teacher ID card PNG images
- 💰 **Credit System**: Check-in, invite, and card key redemption for earning credits
- 🔐 **Secure & Reliable**: MySQL database with environment variable configuration
- ⚡ **Concurrency Control**: Smart management of concurrent requests for stability
- 👥 **Management Features**: Complete user management and credit management system
- 🔐 **CAPTCHA Support**: Manual token or automatic solving (CapSolver, 2captcha, Anti-Captcha, CapMonster) for the SheerID 2026 API
- 🧩 **Per-platform program IDs**: every platform has its own configurable SheerID `programId` (.env or live admin command)
- 🔁 **Automatic CAPTCHA retry**: a rejected token is re-solved once and the request is retried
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

### 🚀 What's New in v2.1.0 (platform control & CAPTCHA automation)

- **CapSolver integration** (plus Anti-Captcha and CapMonster) - the API key is read from
  `.env` (`CAPSOLVER_API_KEY` or `CAPTCHA_API_KEY`)
- **Per-platform program IDs** - every platform resolves its own `programId`
  (`.env` override, live `/setprogram` command or the shipped default)
- **Live program ID management** - `/programs`, `/setprogram`, `/resetprogram` admin
  commands (changes apply instantly, no restart)
- **Health monitoring** - `/health` reports database, CAPTCHA and concurrency state
- **Automatic CAPTCHA retry** - a rejected token is re-solved once and the request is
  retried automatically
- **Per-platform CAPTCHA settings** - service, API key, site key and page URL can differ
  per platform
- **Concurrency tuning** - `VERIFY_MAX_CONCURRENCY` and `VERIFY_CONCURRENCY_<TYPE>`
- **Verification history** - `/history` for users and `/check <verification_id>` for any platform
- **New test suite** - 175 tests (unit + socket level CAPTCHA integration tests)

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

The suite is split into three kinds of tests:

| Kind | What it verifies | Needs network / API key |
|------|------------------|-------------------------|
| Unit tests (`test_captcha_services.py`, ...) | payloads, status handling, error paths with a fake HTTP client | no |
| Integration tests (`test_captcha_integration.py`) | the **real** solver code over **real TCP sockets** against a local server that implements the CapSolver `createTask`/`getTaskResult` contract | no (localhost only) |
| Live smoke test | a real `api.capsolver.com` call | **yes** - API key + internet |

To verify the integration against the **real** service (costs provider balance and
needs outbound network access), use the bundled smoke test:

```bash
# Show the resolved configuration only (no API call, no cost)
python scripts/capsolver_smoke_test.py --platform one --dry-run

# Solve one real CAPTCHA and print the token length (the token itself is truncated)
python scripts/capsolver_smoke_test.py --platform one
```

The script masks the API key, prints the detected task type and exits with
`0` (solved), `1` (failed) or `2` (not configured).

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
/check <id>         # Check the status of any verification
/history            # Show your recent verifications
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
/programs                                    # Show program IDs + CAPTCHA status per platform
/health                                      # Database, CAPTCHA and concurrency health
/setprogram <platform> <program_id>          # Update a platform program ID (no restart)
/resetprogram <platform>                     # Remove a program ID override
```

### Program IDs (per platform)

Every platform (`one`, `k12`, `spotify`, `bolt`, `youtube`, `military`) has its own
SheerID `programId`. The value is resolved in this order:

1. **Runtime override** - `/setprogram <platform> <program_id>` (stored in the database, active immediately)
2. **Environment variable** - `SHEERID_PROGRAM_ID_<PLATFORM>` in `.env`
3. **Default** - the value shipped in `<platform>/config.py`

```env
SHEERID_PROGRAM_ID_ONE=67c8c14f5f17a83b745e3f82
SHEERID_PROGRAM_ID_K12=68d47554aa292d20b9bec8f7
SHEERID_PROGRAM_ID_SPOTIFY=63fd266996552d469aea40e1
SHEERID_PROGRAM_ID_BOLT=68cc6a2e64f55220de204448
SHEERID_PROGRAM_ID_YOUTUBE=67c8c14f5f17a83b745e3f82
SHEERID_PROGRAM_ID_MILITARY=68d47554aa292d20b9bec8f7
```

Invalid values (anything other than 24 hexadecimal characters) are rejected and the
default is used instead, so a typo can never break a verification flow.
Use `/programs` to check the active ID and its source for every platform.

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
├── scripts/                # Manual tooling (not used by the bot at runtime)
│   └── capsolver_smoke_test.py  # real API smoke test (costs provider balance)
├── tests/                  # Test suite (unittest, no external services needed)
└── utils/                  # Utility functions
    ├── messages.py
    ├── concurrency.py
    ├── checks.py
    ├── platforms.py        # Platform registry (program IDs, CAPTCHA settings)
    ├── captcha_solver.py   # CapSolver / 2captcha / Anti-Captcha / CapMonster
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
| `CAPTCHA_SERVICE` | ❌ | `capsolver`, `2captcha`, `anticaptcha`, `capmonster` or empty (manual tokens only) |
| `CAPTCHA_API_KEY` | ❌ | Generic solving API key (fallback for the service specific keys) |
| `CAPSOLVER_API_KEY` | ❌ | CapSolver API key (takes precedence over `CAPTCHA_API_KEY`) |
| `TWOCAPTCHA_API_KEY` | ❌ | 2captcha API key (alias: `CAPTCHA_API_KEY_2CAPTCHA`) |
| `ANTICAPTCHA_API_KEY` | ❌ | Anti-Captcha API key (alias: `CAPTCHA_API_KEY_ANTICAPTCHA`) |
| `CAPMONSTER_API_KEY` | ❌ | CapMonster API key (alias: `CAPTCHA_API_KEY_CAPMONSTER`) |
| `CAPTCHA_SOLVE_TIMEOUT` | ❌ | Max seconds to wait for a solved token (default: 120) |
| `CAPTCHA_SOLVE_INTERVAL` | ❌ | Delay between solver polls in seconds (default: 2) |
| `CAPTCHA_TASK_TYPE` | ❌ | `auto`, `hcaptcha`, `turnstile` or `recaptcha` (default: auto) |
| `CAPTCHA_PAGE_ACTION` | ❌ | reCAPTCHA v3 action name sent to the solver (default: `verify`) |
| `CAPSOLVER_API_BASE` | ❌ | Override the CapSolver API base URL (default: `https://api.capsolver.com`) |
| `CAPTCHA_TASK_EXTRA` | ❌ | JSON object merged into every solver task, e.g. `{"isInvisible": true}` |
| `SHEERID_CAPTCHA_SITEKEY` | ❌ | Site key used for automatic solving |
| `SHEERID_CAPTCHA_PAGE_URL` | ❌ | Page URL used for automatic solving |
| `SHEERID_PROGRAM_ID_<PLATFORM>` | ❌ | Per-platform SheerID program ID override |
| `CAPTCHA_SERVICE_<PLATFORM>` | ❌ | Per-platform solving service override |
| `CAPTCHA_API_KEY_<PLATFORM>` | ❌ | Per-platform solving API key override |
| `SHEERID_CAPTCHA_SITEKEY_<PLATFORM>` | ❌ | Per-platform site key override |
| `VERIFY_MAX_CONCURRENCY` | ❌ | Global concurrency cap (default: auto from CPU/RAM) |
| `VERIFY_CONCURRENCY_<TYPE>` | ❌ | Per verification type concurrency limit |

### Updating programId

If verification keeps failing, the `programId` may have expired. Update steps:

1. Visit the corresponding service verification page, open browser developer tools (F12) → Network tab
2. Start the verification flow, look for `https://services.sheerid.com/rest/v2/verification/` requests
3. Extract the `programId` from the request (24 hexadecimal characters)

Then update it in one of three ways - no code change required:

| Method | How | When it applies |
|--------|-----|-----------------|
| Live command | `/setprogram spotify <program_id>` | Immediately, stored in the database |
| Environment | `SHEERID_PROGRAM_ID_SPOTIFY=<program_id>` in `.env` | On restart |
| Source default | `spotify/config.py` → `PROGRAM_ID` | On restart |

Platform keys: `one`, `k12`, `spotify`, `bolt`, `youtube`, `military`
(you can also use the command, e.g. `/setprogram /verify3 <program_id>`).

Run `/programs` to see the active ID and its source for every platform.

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

The bot can automatically solve CAPTCHA challenges with a third-party solving service.
Supported services: **CapSolver** (`capsolver`), **2captcha**, **Anti-Captcha** and
**CapMonster**. This is optional — if not configured, users must provide a manual token.

**To enable automatic CAPTCHA solving (CapSolver example):**

1. Add these variables to your `.env` file:

```env
CAPTCHA_SERVICE=capsolver
CAPSOLVER_API_KEY=your_capsolver_api_key_here
CAPTCHA_SOLVE_TIMEOUT=120
CAPTCHA_SOLVE_INTERVAL=2
CAPTCHA_TASK_TYPE=auto
SHEERID_CAPTCHA_SITEKEY=your_sheerid_hcaptcha_sitekey_here
SHEERID_CAPTCHA_PAGE_URL=https://services.sheerid.com/verify/
```

2. Get your API key from [capsolver.com](https://capsolver.com)
   (or 2captcha.com / anti-captcha.com / capmonster.cloud)
3. Get the SheerID hCaptcha/Turnstile sitekey from the verification page DevTools

`CAPTCHA_API_KEY` is used as a fallback when no service specific key is set, and
`CAPTCHA_TASK_TYPE=auto` detects hCaptcha / Cloudflare Turnstile / reCAPTCHA v3 from
the site key automatically.

**Service API key variables:** each service has its own variable, checked in this order:
`CAPTCHA_API_KEY_<PLATFORM>` → `CAPTCHA_API_KEY_<SERVICE>` → `CAPSOLVER_API_KEY` /
`TWOCAPTCHA_API_KEY` / `ANTICAPTCHA_API_KEY` / `CAPMONSTER_API_KEY` → `CAPTCHA_API_KEY`.

**What is sent to CapSolver** (`POST https://api.capsolver.com/createTask`, then
`POST https://api.capsolver.com/getTaskResult` polling every `CAPTCHA_SOLVE_INTERVAL`
seconds until `CAPTCHA_SOLVE_TIMEOUT`):

| CAPTCHA type | CapSolver task |
|--------------|----------------|
| hCaptcha | `HCaptchaTaskProxyLess` |
| Cloudflare Turnstile | `AntiTurnstileTaskProxyLess` |
| reCAPTCHA v3 | `ReCaptchaV3TaskProxyLess` (+ `pageAction`) |

**Per-platform overrides** (each platform can use a different service, key or site key):

```env
CAPTCHA_SERVICE_SPOTIFY=capsolver
CAPTCHA_API_KEY_SPOTIFY=your_key_here
SHEERID_CAPTCHA_SITEKEY_YOUTUBE=your_sitekey
SHEERID_CAPTCHA_PAGE_URL_SPOTIFY=https://services.sheerid.com/verify/spotify-student/
```

**How it works:**
- If a user provides a manual CAPTCHA token as the 2nd argument, it is used directly.
- If no manual token is provided, the bot attempts automatic solving via the configured service.
- When SheerID rejects a token (`invalidCaptchaToken`), the bot solves a **new** token
  once and retries the request automatically.
- Automatic solving typically takes 30-120 seconds.
- Credits are refunded if CAPTCHA solving fails.
- API keys are only read from the environment: they are never written to the database,
  never printed in logs and never echoed back to Telegram users (`/programs` only reports
  `api key: set|missing`).

**Error handling:** `errorId != 0` answers are logged with their `errorCode` /
`errorDescription` and abort the attempt (no retry, so a bad key or an empty balance is
not hammered). Network errors, HTTP 429 and 5xx answers while polling are retried up to
3 times in a row (`max_transient_errors`) because the task was already paid for. A
non-JSON answer, an unknown `status` or a `ready` status without a token is treated as a
failure. Every failure returns `None`, so the caller refunds the user's credit.

**Provider specific options:** `CAPTCHA_TASK_EXTRA` is a JSON object merged into every
task payload (mandatory fields always win), e.g. `CAPTCHA_TASK_EXTRA={"isInvisible": true}`
for an invisible hCaptcha widget. Invalid JSON is ignored with a warning, so a typo can
never break verification.

**Endpoints used:** `POST https://api.capsolver.com/createTask` and
`POST https://api.capsolver.com/getTaskResult` (the base URL can be overridden with
`CAPSOLVER_API_BASE`). The API key travels only in the request body (`clientKey`), never
in a URL, a log line or a Telegram message.

**Concurrency tuning (optional):**

```env
VERIFY_MAX_CONCURRENCY=20          # global cap
VERIFY_CONCURRENCY_SPOTIFY_STUDENT=4  # per verification type
```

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
