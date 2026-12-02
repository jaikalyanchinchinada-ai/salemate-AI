# PROJECT_STATUS.md — SalesMate AI

Last Updated: 2026-12-02

## Completed Features
- **P0 Core Backend**:
  - `backend/config.py`: Centralized configuration, `.env` loading, `Settings` dataclass (`LLM_PROVIDER=auto`, Anthropic Claude primary + optional free Google Gemini API fallback), secret-redacting log filter (`***REDACTED_API_KEY***`).
  - `backend/schemas.py`: Pydantic v2 request/response schemas with whitespace trimming and character limits.
  - `backend/database.py`: Thread-safe `DatabaseManager` managing `products.json`, `orders.json`, persistent `tickets.json`, bounded session memory, captured customer leads (with sample records flagged `is_sample: true`), and live analytics counters.
  - `backend/prompts.py`: `BASIC_SYSTEM_PROMPT` and structured XML `IMPROVED_SYSTEM_PROMPT` (`PROMPT_LIBRARY`).
  - `backend/tools.py`: Anthropic tool schemas (`TOOLS_SCHEMA`) and validated Python implementations for `get_product_details`, `check_order_status`, `create_support_ticket`, and `collect_customer_details`.
  - `backend/agent.py`: `SalesMateAgent` with multi-round Claude & Gemini tool calling (`max_tool_rounds=5`), deterministic 7-intent classification (`detect_intent`), missing API key handling, and safe API error handling.
  - `backend/main.py`: FastAPI endpoints (`/health`, `/chat`, `/api/products`, `/api/orders`, `/api/tickets`, `/api/customers`, `/api/sessions`, `/api/analytics`, `/api/prompts`, `/api/prompts/compare`), 32KB payload limit middleware, and static dashboard serving at `/`.
- **P1 Frontend Dashboard**:
  - `frontend/index.html`, `frontend/style.css`, `frontend/script.js`: 6-page responsive SaaS dashboard (Overview, AI Chat + Execution Inspector, Customer Insights, Support Tickets, Prompt Testing Lab, Analytics) wired directly to backend endpoints.
- **P2 Evaluation, Testing & Documentation**:
  - `evaluations/test_cases.json`: 20 test scenarios covering product inquiry/availability/recommendation, order tracking/invalid/missing, refund inquiry, angry customer, delayed delivery, human support, missing customer info, follow-up, unknown/unrelated/repeated questions, tool failure, API error, ambiguous intent, multiple requests, and prompt injection.
  - `evaluations/evaluate.py`: Deterministic prompt structure audit + objective/rubric scorer + live Claude comparison runner.
  - `tests/test_tools.py` & `tests/test_agent.py`: Deterministic unit & FastAPI integration tests + optional live API smoke test.
  - `README.md`, `.env.example`, `.gitignore`, `requirements.txt`.

## Technical Decisions
1. **No extra LLM call for intent detection**: `detect_intent()` uses deterministic keyword + executed-tool signals to save latency and API cost.
2. **Thread-safe JSON storage**: `DatabaseManager` uses `threading.RLock()` and accepts a configurable `data_dir` so tests run in isolated temp directories without mutating `data/tickets.json`.
3. **Zero-token offline evaluation mode**: Prompt Testing Lab separates deterministic structural audits (`mode="deterministic_preview"`) from live Claude runs (`mode="live_claude"`).

## Commands Executed & Verification
- `.venv/bin/pip install -r requirements.txt` -> Exited 0 (FastAPI, Uvicorn, Anthropic SDK, Pydantic, python-dotenv, pytest, httpx installed).
- `.venv/bin/python -c "from fastapi.testclient import TestClient; from backend.main import app; ..."` -> `200 OK` on `/health`.
- `.venv/bin/pytest -v` -> **15 passed, 1 skipped** (`test_live_llm_api_smoke` skipped because neither `GEMINI_API_KEY` nor `ANTHROPIC_API_KEY` is set).
- `.venv/bin/python evaluations/evaluate.py` -> Loaded 20 scenarios; Basic Prompt `1/8`, Improved Prompt `8/8`.

## Known Problems / Environment Notes
- Neither `GEMINI_API_KEY` nor `ANTHROPIC_API_KEY` is currently configured in `.env`, so live LLM chat and live Prompt Lab runs are ready in code but unexecuted against the live endpoint.
- `screenshots/` directory is created and ready; live UI screenshots can be captured once `.env` is configured and the server is started.

## Remaining Tasks / Exact Next Action for User
1. Set a free `GEMINI_API_KEY` (from Google AI Studio) or `ANTHROPIC_API_KEY` in `.env`.
2. Start the server: `.venv/bin/uvicorn backend.main:app --reload` (or `.venv\Scripts\activate && uvicorn backend.main:app --reload` on Windows).
3. Run `pytest -v` and `python evaluations/evaluate.py --live` to verify live tool calling and capture Prompt Lab comparison metrics + dashboard screenshots.
