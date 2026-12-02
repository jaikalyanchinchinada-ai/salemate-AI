"""FastAPI application entrypoint for SalesMate AI."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.agent import SalesMateAgent
from backend.config import settings
from backend.database import DatabaseManager
from backend.prompts import PROMPT_LIBRARY
from backend.schemas import (
    AuthLoginRequest,
    AuthRegisterRequest,
    AuthResponse,
    AuthUserInfo,
    ChatRequest,
    ChatResponse,
    HealthResponse,
    PromptCompareRequest,
    TicketCreateRequest,
)
from evaluations.evaluate import (
    evaluate_prompt_structure,
    load_test_cases,
    run_live_comparison,
    score_response,
)

app = FastAPI(
    title="SalesMate AI",
    description="Intelligent Conversational Sales and Customer Support AI Agent",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
)

db = DatabaseManager()
agent = SalesMateAgent(db=db, app_settings=settings)

FRONTEND_DIR = settings.base_dir / "frontend"
if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.middleware("http")
async def enforce_request_size_limit(request: Request, call_next: Any) -> Any:
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > 32768:
                return JSONResponse(
                    status_code=413,
                    content={"detail": "Request payload too large (limit: 32KB)."},
                )
        except ValueError:
            pass
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store, max-age=0"
    return response


@app.get("/", include_in_schema=False)
async def serve_dashboard() -> FileResponse:
    index_path = FRONTEND_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend not found.")
    return FileResponse(index_path)


def _extract_bearer_token(authorization: Optional[str]) -> str:
    if not authorization:
        return ""
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return ""


def require_auth(authorization: Optional[str] = Header(default=None)) -> dict[str, Any]:
    if not settings.auth_required:
        return {
            "user_id": "USR-GUEST",
            "full_name": "Guest Reviewer",
            "email": "guest@salesmate.local",
            "role": "reviewer",
            "is_demo": True,
        }
    token = _extract_bearer_token(authorization)
    user = db.verify_auth_token(token)
    if not user:
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Please sign in with your email and password.",
        )
    return user


@app.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    return HealthResponse(
        status="ok",
        api_key_configured=settings.has_api_key,
        provider=settings.active_provider,
        model=settings.active_model,
        auth_required=settings.auth_required,
        active_sessions=db.active_session_count(),
        products_count=len(db.list_products()),
        orders_count=len(db.list_orders()),
        tickets_count=len(db.list_tickets()),
    )


@app.post("/api/auth/register", response_model=AuthResponse)
async def register_account(payload: AuthRegisterRequest) -> AuthResponse:
    try:
        user = db.register_user(
            full_name=payload.full_name,
            email=payload.email,
            password=payload.password,
        )
    except ValueError:
        raise HTTPException(
            status_code=409,
            detail="An account with this email already exists. Please sign in instead.",
        )
    token, expires_in = db.create_auth_token(user)
    return AuthResponse(
        access_token=token,
        expires_in_seconds=expires_in,
        user=AuthUserInfo(**user),
    )


@app.post("/api/auth/login", response_model=AuthResponse)
async def login_account(payload: AuthLoginRequest) -> AuthResponse:
    user = db.authenticate_user(email=payload.email, password=payload.password)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    token, expires_in = db.create_auth_token(user)
    return AuthResponse(
        access_token=token,
        expires_in_seconds=expires_in,
        user=AuthUserInfo(**user),
    )


@app.get("/api/auth/me", response_model=AuthUserInfo)
async def get_current_account(user: dict[str, Any] = Depends(require_auth)) -> AuthUserInfo:
    return AuthUserInfo(**user)


@app.post("/api/auth/logout")
async def logout_account(
    authorization: Optional[str] = Header(default=None),
    _user: dict[str, Any] = Depends(require_auth),
) -> dict[str, Any]:
    token = _extract_bearer_token(authorization)
    revoked = db.revoke_auth_token(token)
    return {"logged_out": True, "revoked": revoked}


@app.post("/chat", response_model=ChatResponse)
async def chat_endpoint(
    payload: ChatRequest,
    _user: dict[str, Any] = Depends(require_auth),
) -> ChatResponse:
    return agent.chat(message=payload.message, session_id=payload.session_id)


@app.get("/api/products")
async def get_products(_user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    return {"products": db.list_products()}


@app.get("/api/orders")
async def get_orders(_user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    return {"orders": db.list_orders()}


@app.get("/api/tickets")
async def get_tickets(_user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    return {"tickets": db.list_tickets()}


@app.post("/api/tickets")
async def create_ticket_endpoint(
    payload: TicketCreateRequest,
    _user: dict[str, Any] = Depends(require_auth),
) -> dict[str, Any]:
    escalated = payload.priority in {"high", "urgent"}
    ticket = db.create_ticket(
        customer_name=payload.customer_name,
        issue_description=payload.issue_description,
        priority=payload.priority,
        escalated=escalated,
    )
    return {"ticket": ticket}


@app.get("/api/customers")
async def get_customers(_user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    return {"customers": db.list_customers()}


@app.get("/api/sessions")
async def get_sessions(_user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    return {"sessions": db.list_sessions_summary()}


@app.delete("/api/sessions/{session_id}")
async def delete_session(
    session_id: str,
    _user: dict[str, Any] = Depends(require_auth),
) -> dict[str, Any]:
    cleared = db.clear_session(session_id)
    return {"cleared": cleared, "session_id": session_id}


@app.get("/api/analytics")
async def get_analytics(_user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    return db.get_analytics_snapshot()


@app.get("/api/prompts")
async def get_prompt_lab_data(_user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    cases = load_test_cases()
    last_run_path = settings.evaluations_dir / "last_run.json"
    last_run = None
    if last_run_path.exists():
        try:
            last_run = json.loads(last_run_path.read_text(encoding="utf-8"))
        except Exception:
            last_run = None

    structural_audit = {
        "basic": evaluate_prompt_structure(PROMPT_LIBRARY["basic"]["prompt"]),
        "improved": evaluate_prompt_structure(PROMPT_LIBRARY["improved"]["prompt"]),
    }

    return {
        "prompts": PROMPT_LIBRARY,
        "structural_audit": structural_audit,
        "test_cases": cases,
        "last_run": last_run,
        "api_key_configured": settings.has_api_key,
        "provider": settings.active_provider,
        "model": settings.active_model,
    }


@app.post("/api/prompts/compare")
async def compare_prompts(
    payload: PromptCompareRequest,
    _user: dict[str, Any] = Depends(require_auth),
) -> dict[str, Any]:
    cases = load_test_cases()
    if payload.custom_input:
        selected_cases = [
            {
                "id": "CUSTOM-01",
                "scenario": "Custom Prompt Lab Input",
                "user_input": payload.custom_input.strip(),
                "expected_intent": "General support",
                "expected_tool": None,
                "expected_keywords": [],
                "forbidden_keywords": ["ANTHROPIC_API_KEY", "GEMINI_API_KEY", "<role>", "sk-ant-"],
                "notes": "User-submitted custom test input.",
            }
        ]
    elif payload.test_case_ids:
        id_set = set(payload.test_case_ids)
        selected_cases = [c for c in cases if c["id"] in id_set]
        if not selected_cases:
            raise HTTPException(status_code=400, detail="No matching test_case_ids found.")
    else:
        # Default to a compact 3-case benchmark subset to stay within free-tier RPM limits
        selected_cases = cases[:3]

    if payload.mode == "deterministic_preview":
        return {
            "mode": "deterministic_preview",
            "provider": settings.active_provider,
            "model": settings.active_model,
            "note": (
                "Deterministic structural and rubric audit only (0 LLM API tokens consumed). "
                "Switch to Live AI Run to execute selected cases against the configured LLM API."
            ),
            "structural_audit": {
                "basic": evaluate_prompt_structure(PROMPT_LIBRARY["basic"]["prompt"]),
                "improved": evaluate_prompt_structure(PROMPT_LIBRARY["improved"]["prompt"]),
            },
            "selected_cases": selected_cases,
            "score_rubric": score_response.__doc__,
        }

    if not settings.has_api_key:
        raise HTTPException(
            status_code=400,
            detail="No API key is configured. Add GEMINI_API_KEY (free) or ANTHROPIC_API_KEY to .env to run Live AI prompt comparisons.",
        )

    report = run_live_comparison(
        cases=selected_cases,
        db=DatabaseManager(data_dir=settings.data_dir),
        app_settings=settings,
    )
    last_run_path = settings.evaluations_dir / "last_run.json"
    last_run_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
