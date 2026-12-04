# SalesMate AI — Intelligent Conversational Sales & Customer Support Agent

SalesMate AI is a full-stack conversational AI agent built with **FastAPI**, the **Anthropic Python SDK (Claude)**, **Pydantic**, and a vanilla **HTML/CSS/JavaScript** SaaS dashboard. It demonstrates structured prompt engineering, multi-round LLM tool calling, session memory, deterministic intent classification, prompt evaluation, and safe local ticket persistence.

---

## Problem Statement
Customer support teams frequently face repetitive product questions, order-tracking lookups, delayed-delivery complaints, and inconsistent manual triage. Basic single-line LLM prompts often hallucinate product prices or order statuses, skip clarifying questions, or leak internal instructions under prompt injection.

## Solution
SalesMate AI pairs a structured XML system prompt with real Python backend tools executed through Claude's native tool-use loop:
- Grounds every product spec, stock count, and order ETA in verified JSON tool outputs.
- Logs support tickets and escalations directly to local JSON storage (`data/tickets.json`).
- Retains bounded per-session conversation history and detects customer intent deterministically without extra LLM calls.
- Includes a **Prompt Testing Lab** to compare a minimal Basic prompt against the production Improved prompt on identical test scenarios.

---

## Features
- **Conversational AI Chat (`POST /chat`)**: Real Anthropic Claude API integration with multi-round tool execution, token tracking, and graceful error handling (missing API key, auth failures, rate limits, connection errors).
- **4 Validated Python Tools**:
  1. `get_product_details(product_name)` — catalog search by name, ID, or keyword.
  2. `check_order_status(order_id)` — order tracking, carrier, ETA, and refund notes.
  3. `create_support_ticket(customer_name, issue_description, priority)` — creates & persists tickets with automatic escalation flagging for `high`/`urgent` priority.
  4. `collect_customer_details(name, email, phone, requirement)` — validates email/phone and records customer leads.
- **Session Memory & Intent Detection**: Maintains bounded session context (`MAX_HISTORY_MESSAGES`) and classifies 7 intents (`Product inquiry`, `Product recommendation`, `Order tracking`, `Complaint`, `Refund inquiry`, `General support`, `Human assistance`) deterministically.
- **7-Page Role-Aware SaaS Dashboard**: Overview, AI Chat (with live Agent Execution Inspector), and user-scoped Support Tickets for customers, plus Owner-only Customer Insights, Analytics, Prompt Testing Lab, and Owner Activity Monitor.
- **Prompt Engineering Lab & 20 Test Scenarios**: Side-by-side comparison of Basic vs. Improved prompts with deterministic structural audits and live Claude/Gemini evaluation support (Website Owner only).
- **Role-Based Access Control (RBAC) & Gmail Verification**: Salted PBKDF2-SHA256 authentication with real 6-digit SMTP verification codes (`/api/auth/*`), 8-hour bearer tokens, strict **Website Owner** (`role="owner"`) enforcement on `/api/database`, `/api/owner/activity`, `/api/customers`, `/api/analytics`, and `/api/prompts*` (`403 Forbidden` for standard users), pre-seeded demo customer (`demo.reviewer@gmail.com` / `SalesMate#2026`) and Website Owner (`owner@salesmate.ai` / `OwnerAdmin#2026`) accounts, `.env` credential isolation, `.gitignore` rules (`data/users.json`, `data/salesmate.db*`, `.env`), root-logger secret redaction, 32KB payload limit, and safe mock datasets only.

---

## Tech Stack
- **Backend**: Python 3.11+, FastAPI, Uvicorn, Pydantic v2, Anthropic Python SDK, `python-dotenv`
- **Frontend**: Semantic HTML5, CSS3, Vanilla JavaScript (served statically by FastAPI)
- **Data**: Unified SQLite 3 database (`data/salesmate.db`, WAL mode) persisting 13 tables (products, orders, tickets, customers, users, auth tokens, OTP verifications, sessions, messages, tool logs, analytics, prompt evaluations, `activity_logs`), seeded from safe JSON mock datasets (`data/products.json`, `data/orders.json`, `data/tickets.json`)
- **Testing & Evaluation**: `pytest`, `httpx`, custom evaluation runner (`evaluations/evaluate.py`)

---

## Architecture Diagram

```text
+-----------------------+        HTTP/JSON        +---------------------------+
|   Frontend Dashboard  | <---------------------> |   FastAPI Backend         |
|  (HTML / CSS / JS)    |                         |   (backend/main.py)       |
| - Overview & Insights |                         +-------------+-------------+
| - AI Chat + Inspector |                                       |
| - Tickets & Analytics |                                       v
| - Prompt Testing Lab  |                         +---------------------------+
+-----------------------+                         |   SalesMateAgent          |
                                                  |   (backend/agent.py)      |
                                                  | - Session Memory          |
                                                  | - Intent Detection        |
                                                  | - Multi-round Tool Loop   |
                                                  +------+-------------+------+
                                                         |             |
                                    Anthropic SDK        |             | Validated Dispatch
                                    (messages.create)    v             v
                                                  +-----------+  +------------+
                                                  | Claude API|  | Python     |
                                                  | (System   |  | Tools      |
                                                  |  Prompts) |  | (tools.py) |
                                                  +-----------+  +-----+------+
                                                                       |
                                                                       v
                                                                 +------------+
                                                                 | JSON Store |
                                                                 | (data/*.json)
                                                                 +------------+
```

---

## Claude API Integration & Prompt Engineering Approach
- **Model Configuration**: Centralized in `backend/config.py` (`CLAUDE_MODEL`, `MAX_TOKENS`, `MAX_HISTORY_MESSAGES`, `REQUEST_MAX_CHARS`).
- **Basic vs. Improved Prompt (`backend/prompts.py`)**:
  - **Basic Prompt**: Minimal 24-word instruction (`1/8` structural audit criteria).
  - **Improved Prompt**: Structured XML sections (`<role>`, `<context>`, `<objectives>`, `<constraints>`, `<examples>`, `<output_format>`) scoring `8/8` on structural criteria, including anti-hallucination rules, missing-argument clarification, escalation policy, and prompt-injection defense.

### Tool Calling Workflow
1. User sends a message to `POST /chat` with an optional `session_id`.
2. `SalesMateAgent` loads trimmed session history and sends the conversation + `TOOLS_SCHEMA` to Claude.
3. If Claude returns `tool_use` blocks, `backend/tools.py` validates arguments, runs the real Python function against `DatabaseManager`, records timing and success metadata, and returns `tool_result` JSON to Claude (up to `max_tool_rounds = 5`).
4. Claude generates a grounded final response; `SalesMateAgent` detects intent, updates session history and analytics, and returns `ChatResponse`.

---

## Installation & Setup

### Windows (PowerShell / Command Prompt)
```bat
git clone <your-repo-url>
cd salemate-AI
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

### macOS / Linux
```bash
git clone <your-repo-url>
cd salemate-AI
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

### Environment Configuration (`.env`)
Edit `.env` and add **either** a free Google Gemini API key (recommended for free live testing) or an Anthropic Claude API key:
```ini
LLM_PROVIDER=auto

# Option A: Free Google Gemini API key (https://aistudio.google.com/apikey)
GEMINI_API_KEY=your_gemini_api_key_here
GEMINI_MODEL=gemini-3.5-flash-lite

# Option B: Anthropic Claude API key (https://console.anthropic.com/)
ANTHROPIC_API_KEY=your_anthropic_api_key_here
CLAUDE_MODEL=claude-sonnet-4-20250514

MAX_TOKENS=1024
MAX_HISTORY_MESSAGES=16
REQUEST_MAX_CHARS=2000
LOG_LEVEL=INFO
AUTH_REQUIRED=true
DEMO_USER_EMAIL=demo.reviewer@gmail.com
DEMO_USER_PASSWORD=SalesMate#2026
OWNER_EMAIL=owner@salesmate.ai
OWNER_PASSWORD=OwnerAdmin#2026

# Gmail SMTP for real 6-digit email verification codes (use a 16-char Google App Password)
SMTP_HOST=smtp.gmail.com
SMTP_PORT=587
SMTP_USER=your_gmail_address@gmail.com
SMTP_PASSWORD=your_16_char_gmail_app_password
```
> **Security Note**: Never commit `.env` or share your `GEMINI_API_KEY` / `ANTHROPIC_API_KEY`. `.gitignore` excludes `.env` and `.venv/`.

---

## Run Instructions
From the project root (`salemate-AI/`):
```bash
uvicorn backend.main:app --reload
```
Then open **http://127.0.0.1:8000** in your browser. FastAPI serves both the API (`/health`, `/chat`, `/api/*`) and the dashboard UI (`/`).

### Deploy on Render (`render.yaml` Blueprint)
This repository includes a production-ready [`render.yaml`](render.yaml), [`Dockerfile`](Dockerfile), and [`Procfile`](Procfile):
1. In the [Render Dashboard](https://dashboard.render.com/), click **New + -> Blueprint** and connect `jaikalyanchinchinada-ai/salemate-AI` (`main` branch).
2. Render automatically detects `render.yaml` (`pip install -r requirements.txt`, `uvicorn backend.main:app --host 0.0.0.0 --port $PORT`, health check `/health`).
3. Fill in the secret prompt variables when asked (`GEMINI_API_KEY`, `SMTP_USER`, `SMTP_PASSWORD`, `OWNER_PASSWORD`) and deploy.
4. *(Free Render Tier OTP Setup — Important)*: Render's free plan blocks outbound SMTP ports (`25`, `465`, `587`), so `smtp.gmail.com:587` will time out on Render Free. To send real 6-digit OTP verification emails over HTTPS (`443`), configure **one** of these free options in Render **Environment**:
   - **Option 1 — Free Gmail Apps Script Webhook (`EMAIL_WEBHOOK_URL`)**: Create a project at [script.google.com](https://script.google.com/), paste the snippet below, deploy as **Web app** (`Execute as: Me`, `Who has access: Anyone`), and paste the `/exec` URL into `EMAIL_WEBHOOK_URL` (plus matching `EMAIL_WEBHOOK_SECRET`):
     ```javascript
     function doPost(e) {
       var data = JSON.parse(e.postData.contents);
       var expectedSecret = "REPLACE_WITH_YOUR_SECRET"; // match EMAIL_WEBHOOK_SECRET
       if (expectedSecret && data.secret !== expectedSecret) {
         return ContentService.createTextOutput(JSON.stringify({ ok: false, error: "Unauthorized" })).setMimeType(ContentService.MimeType.JSON);
       }
       GmailApp.sendEmail(data.to, data.subject, data.text, { htmlBody: data.html });
       return ContentService.createTextOutput(JSON.stringify({ ok: true })).setMimeType(ContentService.MimeType.JSON);
     }
     ```
   - **Option 2 — Brevo Free HTTPS API (`BREVO_API_KEY`)**: Verify your single Gmail sender at Brevo (`300` emails/day free) and set `BREVO_API_KEY` and `EMAIL_FROM` in Render **Environment**.
5. *(Optional for Starter+ plans)*: Attach a Persistent Disk at `/var/data` and set `DB_PATH=/var/data/salesmate.db` so SQLite survives redeploys without hiding checked-in `data/products.json` / `data/orders.json` seeds.

---

## Testing & Evaluation Instructions

### 1. Deterministic Unit & Integration Tests (0 LLM API Tokens)
```bash
pytest -v
```
This runs `tests/test_tools.py` and `tests/test_agent.py` (using a mocked Claude client for agent loop, multi-tool execution, session memory, rate-limit errors, and FastAPI endpoints).

### 2. Offline Prompt Structural Audit (0 LLM API Tokens)
```bash
python evaluations/evaluate.py
```

### 3. Live AI Prompt Comparison (Requires `GEMINI_API_KEY` or `ANTHROPIC_API_KEY`)
```bash
python evaluations/evaluate.py --live
```
Runs the first 5 core scenarios from `evaluations/test_cases.json` against both Basic and Improved prompts (or pass `--all` for all non-unit scenarios) and saves the report to `evaluations/last_run.json`.

---

## Actual Verified Test & Evaluation Results
Executed on local workspace environment (Python 3.14.5) with live Google Gemini free-tier (`gemini-3.5-flash-lite`):
- `pytest -v` (deterministic suite): **15 passed** (`tests/test_tools.py` & `tests/test_agent.py` covering tool validation, multi-round Claude & Gemini loops, session memory, error handling, and FastAPI endpoints).
- `pytest -v -k test_live_llm_api_smoke`: **1 passed** (live tool call `check_order_status` on `ORD-1002` returned grounded `"Shipped"` status).
- `python evaluations/evaluate.py --live` (5-case live comparison on `TC-01`–`TC-05`, saved to `evaluations/last_run.json`):
  - **Structural Prompt Audit (0 tokens)**: Basic `1/8` (24 words) vs. Improved `8/8` (461 words).
  - **Basic Prompt**: `92.4%` overall (`80.0%` keyword match, `100.0%` instruction/tool following, `97.0%` relevance/clarity, `0` high hallucination cases; `TC-03` exceeded 900 chars).
  - **Improved Prompt**: `93.4%` overall (`80.0%` keyword match, `100.0%` instruction/tool following, `100.0%` relevance/clarity, `0` high hallucination cases).
  - *Note*: `TC-05` responses accurately said `"I wasn't able to find an order with the ID ORD-9999"` without hallucinating; keyword check required `"not found|couldn't find|could not find|no order"`, accounting for the `80.0%` keyword score on both variants.

---

## Screenshots
Add screenshots of your running dashboard to `screenshots/` after configuring `.env` and starting Uvicorn:
- `screenshots/overview.png` — Dashboard Overview & Mock Catalog
- `screenshots/chat-inspector.png` — AI Chat with Live Tool Execution Inspector
- `screenshots/prompt-lab.png` — Prompt Engineering Comparison Lab

---

## Limitations & Future Improvements
- **Limitations**: Uses local JSON files and in-memory session/analytics storage (not suitable for multi-worker horizontal scaling without a shared database); live LLM responses require an active Anthropic API key.
- **Future Improvements**: SQLite/PostgreSQL persistence for sessions and analytics, streaming SSE responses for `/chat`, automated CI workflow running `pytest` on pull requests, and user authentication for admin ticket actions.
