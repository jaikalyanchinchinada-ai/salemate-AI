# PROJECT_STATUS.md — SalesMate AI

Last Updated: 2026-12-03

## Completed Features
- **P0 Core Backend**:
  - `backend/config.py`: Centralized configuration, `.env` loading, `Settings` dataclass (`LLM_PROVIDER=auto`, Anthropic Claude primary + optional free Google Gemini API fallback, `AUTH_REQUIRED`, `DEMO_USER_*`, `OWNER_*`, Gmail SMTP settings), root-logger secret-redacting filter (`***REDACTED_API_KEY***`).
  - `backend/schemas.py`: Pydantic v2 request/response schemas including auth & OTP verification (`AuthSendCodeRequest`, `AuthVerifyCodeRequest`, `AuthLoginRequest`, `AuthResponse`, `AuthUserInfo`), chat, tickets, and Prompt Lab.
  - `backend/database.py`: Thread-safe unified **SQLite 3 (WAL)** `DatabaseManager` (`data/salesmate.db`, git-ignored) storing 13 persistent tables (`products`, `orders`, `tickets`, `customers`, `users`, `auth_tokens`, `pending_verifications`, `sessions`, `session_messages`, `tool_executions`, `analytics_events`, `prompt_evaluations`, `activity_logs`), auto-seeded from `data/*.json` and mirroring new tickets to `tickets.json`, plus user-scoped queries and Website Owner activity auditing (`log_activity`, `get_owner_activity_report`).
  - `backend/prompts.py`: `BASIC_SYSTEM_PROMPT` and structured XML `IMPROVED_SYSTEM_PROMPT` (`PROMPT_LIBRARY`).
  - `backend/tools.py`: Anthropic tool schemas (`TOOLS_SCHEMA`) and validated Python implementations for `get_product_details`, `check_order_status`, `create_support_ticket`, and `collect_customer_details`.
  - `backend/agent.py`: `SalesMateAgent` with multi-round Claude & Gemini tool calling (`max_tool_rounds=5`), deterministic 7-intent classification (`detect_intent`), missing API key handling, and safe API error handling.
  - `backend/main.py`: FastAPI endpoints (`/health`, `/api/auth/*`, `/chat`, `/api/*`, `/api/owner/activity`) with `require_auth`, `require_owner` (HTTP `403` + `ACCESS_DENIED` audit logging on `/api/database`, `/api/owner/activity`, `/api/customers`, `/api/analytics`, `/api/prompts*`), 32KB payload limit middleware, and static dashboard serving at `/`.
- **P1 Frontend Dashboard**:
  - `frontend/index.html`, `frontend/style.css`, `frontend/script.js`: Email/Gmail + password Sign-In / Create Account overlay (Customer Demo + Website Owner quick fill) + 7-page glass-neumorphic SaaS dashboard (Overview, AI Chat + Execution Inspector, Support Tickets, plus Owner-only Customer Insights, Prompt Testing Lab, Analytics, and Owner Monitor) wired directly to backend endpoints.
- **P2 Evaluation, Testing & Documentation**:
  - `evaluations/test_cases.json`: 20 test scenarios covering product inquiry/availability/recommendation, order tracking/invalid/missing, refund inquiry, angry customer, delayed delivery, human support, missing customer info, follow-up, unknown/unrelated/repeated questions, tool failure, API error, ambiguous intent, multiple requests, and prompt injection.
  - `evaluations/evaluate.py`: Deterministic prompt structure audit + objective/rubric scorer + live Claude comparison runner.
  - `tests/test_tools.py` & `tests/test_agent.py`: Deterministic unit & FastAPI integration tests + optional live API smoke test.
  - `README.md`, `.env.example`, `.gitignore`, `requirements.txt`, `render.yaml`, `Dockerfile`, `.dockerignore`, `Procfile`.

## Technical Decisions
1. **No extra LLM call for intent detection**: `detect_intent()` uses deterministic keyword + executed-tool signals to save latency and API cost.
2. **Thread-safe JSON storage**: `DatabaseManager` uses `threading.RLock()` and accepts a configurable `data_dir` so tests run in isolated temp directories without mutating `data/tickets.json`.
3. **Zero-token offline evaluation mode**: Prompt Testing Lab separates deterministic structural audits (`mode="deterministic_preview"`) from live Claude runs (`mode="live_claude"`).

## Commands Executed & Verification
- `.venv/bin/pip install -r requirements.txt` -> Exited 0 (FastAPI, Uvicorn, Anthropic SDK, Pydantic, python-dotenv, pytest, httpx installed).
- `.venv/bin/pytest -v -k "not test_live_llm_api_smoke"` -> **18 passed**.
- `.venv/bin/pytest -v -k test_live_llm_api_smoke` -> **1 passed** (live `gemini-3.5-flash-lite` tool call on `ORD-1002`).
- `.venv/bin/python evaluations/evaluate.py --live` -> Loaded 20 scenarios; Basic `1/8` vs Improved `8/8` structural audit; 5-case live comparison on `gemini-3.5-flash-lite` (`Basic 92.4%` vs `Improved 93.4%`, saved to `evaluations/last_run.json`).

## Known Problems / Environment Notes
- Live evaluation currently uses `GEMINI_API_KEY` (`gemini-3.5-flash-lite`) because `ANTHROPIC_API_KEY` is not configured; `LLM_PROVIDER=auto` switches back to Claude automatically whenever `ANTHROPIC_API_KEY` is supplied.
- `screenshots/` directory is ready for dashboard UI screenshots captured during your local browser demo.

## Remaining Tasks / Exact Next Action for User
1. Start the app locally: `source .venv/bin/activate && uvicorn backend.main:app --reload` (or `.venv\Scripts\activate && uvicorn backend.main:app --reload` on Windows) and open `http://127.0.0.1:8000`.
2. Save screenshots (`overview.png`, `chat-inspector.png`, `prompt-lab.png`) in `screenshots/` and commit/push updated files to GitHub (`.env` stays excluded by `.gitignore`).
