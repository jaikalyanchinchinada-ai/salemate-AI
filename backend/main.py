"""FastAPI application entrypoint for SalesMate AI."""

from __future__ import annotations

import json
import smtplib
import socket
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Optional

import httpx

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.agent import SalesMateAgent
from backend.config import logger, settings
from backend.database import DatabaseManager
from backend.prompts import PROMPT_LIBRARY
from backend.schemas import (
    AuthLoginRequest,
    AuthResponse,
    AuthSendCodeRequest,
    AuthSendCodeResponse,
    AuthUserInfo,
    AuthVerifyCodeRequest,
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

db = DatabaseManager(db_path=settings.db_path)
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
            "full_name": "Guest Owner",
            "email": "guest@salesmate.local",
            "role": "owner",
            "is_demo": True,
            "email_verified": True,
        }
    token = _extract_bearer_token(authorization)
    user = db.verify_auth_token(token)
    if not user:
        raise HTTPException(
            status_code=401,
            detail="Authentication required. Please sign in with your email and password.",
        )
    return user


def require_owner(user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    if user.get("role") != "owner":
        db.log_activity(
            user_email=user.get("email", "unknown"),
            user_name=user.get("full_name", "Unknown"),
            user_role=user.get("role", "user"),
            action="ACCESS_DENIED",
            details="Attempted to access owner-only database or analytics endpoint",
            status="blocked",
        )
        raise HTTPException(
            status_code=403,
            detail="Website Owner access required. Database and user activity are restricted to site owners.",
        )
    return user


def verify_email_domain(email: str) -> bool:
    """Check whether the email domain resolves in DNS before attempting SMTP delivery."""
    domain = email.rsplit("@", 1)[-1].strip().lower()
    if not domain or "." not in domain:
        return False
    try:
        socket.getaddrinfo(domain, None)
        return True
    except socket.gaierror:
        return False


def _build_verification_email_content(full_name: str, code: str) -> tuple[str, str, str]:
    subject = f"SalesMate AI — Your Verification Code: {code}"
    text_body = (
        f"Hello {full_name},\n\n"
        f"Your SalesMate AI email verification code is: {code}\n\n"
        f"This code expires in 10 minutes. If you did not request this, you can safely ignore this email.\n"
    )
    html_body = f"""
        <div style="font-family:Inter,Arial,sans-serif;max-width:480px;margin:24px auto;padding:24px;border:1px solid #e2e8f0;border-radius:12px;">
          <h2 style="margin:0 0 8px;color:#0f172a;">Verify your email for SalesMate AI</h2>
          <p style="color:#475569;font-size:14px;">Hi {full_name}, enter the 6-digit verification code below to activate your account:</p>
          <div style="margin:20px 0;padding:16px;text-align:center;background:#f8fafc;border-radius:10px;font-family:monospace;font-size:28px;font-weight:700;letter-spacing:6px;color:#4f46e5;">
            {code}
          </div>
          <p style="color:#64748b;font-size:12px;">This code expires in 10 minutes.</p>
        </div>
        """
    return subject, text_body, html_body


def send_verification_email(to_email: str, full_name: str, code: str) -> None:
    """Send a 6-digit verification code via HTTPS email API/webhook or SMTP."""
    subject, text_body, html_body = _build_verification_email_content(full_name, code)
    mode = settings.email_delivery_mode

    if mode == "webhook":
        resp = httpx.post(
            settings.email_webhook_url,
            json={
                "to": to_email,
                "full_name": full_name,
                "code": code,
                "subject": subject,
                "text": text_body,
                "html": html_body,
                "secret": settings.email_webhook_secret,
            },
            follow_redirects=True,
            timeout=15.0,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Webhook HTTP {resp.status_code}")
        try:
            body = resp.json()
            if isinstance(body, dict) and body.get("ok") is False:
                raise RuntimeError(str(body.get("error") or "Webhook delivery failed"))
        except ValueError:
            pass
        return

    if mode == "brevo":
        sender_email = settings.email_from or settings.smtp_from or settings.smtp_user
        if not sender_email:
            raise RuntimeError("Missing sender email: set EMAIL_FROM or SMTP_USER for Brevo.")
        resp = httpx.post(
            "https://api.brevo.com/v3/smtp/email",
            headers={
                "api-key": settings.brevo_api_key,
                "Content-Type": "application/json",
            },
            json={
                "sender": {"name": "SalesMate AI", "email": sender_email},
                "to": [{"email": to_email, "name": full_name}],
                "subject": subject,
                "textContent": text_body,
                "htmlContent": html_body,
            },
            timeout=15.0,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Brevo API HTTP {resp.status_code}")
        return

    if mode == "resend":
        from_addr = settings.email_from or "SalesMate AI <onboarding@resend.dev>"
        resp = httpx.post(
            "https://api.resend.com/emails",
            headers={
                "Authorization": f"Bearer {settings.resend_api_key}",
                "Content-Type": "application/json",
            },
            json={
                "from": from_addr,
                "to": [to_email],
                "subject": subject,
                "text": text_body,
                "html": html_body,
            },
            timeout=15.0,
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Resend API HTTP {resp.status_code}")
        return

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = settings.email_from or settings.smtp_from or settings.smtp_user
    msg["To"] = to_email
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")

    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=12) as server:
            server.login(settings.smtp_user, settings.smtp_password)
            server.send_message(msg)
        return

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=12) as server:
        server.ehlo()
        server.starttls()
        server.ehlo()
        server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)


@app.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    return HealthResponse(
        status="ok",
        api_key_configured=settings.has_api_key,
        provider=settings.active_provider,
        model=settings.active_model,
        auth_required=settings.auth_required,
        smtp_configured=settings.has_smtp_configured,
        email_delivery_mode=settings.email_delivery_mode,
        active_sessions=db.active_session_count(),
        products_count=len(db.list_products()),
        orders_count=len(db.list_orders()),
        tickets_count=len(db.list_tickets()),
    )


@app.post("/api/auth/send-code", response_model=AuthSendCodeResponse)
async def send_email_verification_code(payload: AuthSendCodeRequest) -> AuthSendCodeResponse:
    if not settings.has_smtp_configured:
        raise HTTPException(
            status_code=503,
            detail=(
                "Email verification is not configured yet. Add EMAIL_WEBHOOK_URL, BREVO_API_KEY, or RESEND_API_KEY "
                "for HTTPS cloud delivery (or SMTP_USER + Gmail App Password locally)."
            ),
        )

    if not verify_email_domain(payload.email):
        raise HTTPException(
            status_code=400,
            detail="Email domain does not resolve. Please enter a real Gmail or valid email address.",
        )

    try:
        code = db.create_pending_verification(
            full_name=payload.full_name,
            email=payload.email,
            password=payload.password,
        )
    except ValueError as exc:
        err = str(exc)
        if err == "EMAIL_EXISTS":
            raise HTTPException(
                status_code=409,
                detail="An account with this email already exists. Please sign in instead.",
            )
        if err.startswith("RESEND_COOLDOWN:"):
            wait_s = err.split(":", 1)[1]
            raise HTTPException(
                status_code=429,
                detail=f"Please wait {wait_s} seconds before requesting another verification code.",
            )
        raise HTTPException(status_code=400, detail="Unable to initiate email verification.")

    try:
        send_verification_email(payload.email, payload.full_name, code)
    except smtplib.SMTPAuthenticationError:
        db.clear_pending_verification(payload.email)
        logger.error("SMTP authentication failed when sending verification email.")
        db.log_activity(
            user_email=payload.email,
            user_name=payload.full_name,
            user_role="pending",
            action="OTP_FAILED",
            details="SMTP authentication rejected",
            status="error",
        )
        raise HTTPException(
            status_code=502,
            detail="Gmail SMTP login failed. Check SMTP_USER and your 16-char Gmail App Password.",
        )
    except smtplib.SMTPRecipientsRefused:
        db.clear_pending_verification(payload.email)
        raise HTTPException(
            status_code=400,
            detail="Recipient email address was rejected by the mail server. Please verify your Gmail address.",
        )
    except (TimeoutError, OSError, smtplib.SMTPConnectError) as exc:
        db.clear_pending_verification(payload.email)
        logger.error("Email transport connection error (%s): %s", settings.email_delivery_mode, type(exc).__name__)
        db.log_activity(
            user_email=payload.email,
            user_name=payload.full_name,
            user_role="pending",
            action="OTP_FAILED",
            details=f"Connection error via {settings.email_delivery_mode}: {type(exc).__name__}",
            status="error",
        )
        if settings.email_delivery_mode == "smtp":
            raise HTTPException(
                status_code=502,
                detail=(
                    "Outbound SMTP (ports 25/465/587) timed out or is blocked on this host (Render Free blocks SMTP). "
                    "Set EMAIL_WEBHOOK_URL (free Google Apps Script Gmail webhook) or BREVO_API_KEY in Render Environment."
                ),
            )
        raise HTTPException(
            status_code=502,
            detail="Could not reach verification email service. Check your webhook/API settings.",
        )
    except Exception as exc:
        db.clear_pending_verification(payload.email)
        logger.error("Failed to deliver verification email (%s): %s", settings.email_delivery_mode, type(exc).__name__)
        db.log_activity(
            user_email=payload.email,
            user_name=payload.full_name,
            user_role="pending",
            action="OTP_FAILED",
            details=f"Delivery error ({settings.email_delivery_mode}): {exc}"[:180],
            status="error",
        )
        raise HTTPException(
            status_code=502,
            detail="Could not deliver verification email. Check your HTTPS email API/webhook or SMTP settings.",
        )

    db.log_activity(
        user_email=payload.email,
        user_name=payload.full_name,
        user_role="pending",
        action="OTP_SENT",
        details="Sent 6-digit Gmail verification code",
    )
    return AuthSendCodeResponse(
        sent=True,
        email=payload.email,
        expires_in_seconds=600,
        message=f"Verification code sent to {payload.email}. Check your inbox (and Spam folder).",
    )


@app.post("/api/auth/verify-code", response_model=AuthResponse)
async def verify_email_code(payload: AuthVerifyCodeRequest) -> AuthResponse:
    try:
        user = db.verify_pending_code(email=payload.email, code=payload.code)
    except ValueError as exc:
        err = str(exc)
        if err == "EMAIL_EXISTS":
            raise HTTPException(status_code=409, detail="This account is already registered. Please sign in.")
        if err == "NO_PENDING_CODE":
            raise HTTPException(status_code=400, detail="No verification code found for this email. Request a new code.")
        if err == "CODE_EXPIRED":
            raise HTTPException(status_code=400, detail="Verification code expired. Please request a new code.")
        if err == "TOO_MANY_ATTEMPTS":
            raise HTTPException(status_code=429, detail="Too many incorrect attempts. Please request a new verification code.")
        raise HTTPException(status_code=400, detail="Invalid 6-digit verification code. Please try again.")

    token, expires_in = db.create_auth_token(user)
    db.log_activity(
        user_email=user["email"],
        user_name=user["full_name"],
        user_role=user["role"],
        action="USER_VERIFIED_SIGNUP",
        details="Completed Gmail 6-digit OTP verification and created account",
    )
    return AuthResponse(
        access_token=token,
        expires_in_seconds=expires_in,
        user=AuthUserInfo(**user),
    )


@app.post("/api/auth/register")
async def register_account_blocked() -> None:
    raise HTTPException(
        status_code=400,
        detail="Email verification is required. Request a code via /api/auth/send-code and verify via /api/auth/verify-code.",
    )


@app.post("/api/auth/login", response_model=AuthResponse)
async def login_account(payload: AuthLoginRequest) -> AuthResponse:
    user = db.authenticate_user(email=payload.email, password=payload.password)
    if not user:
        db.log_activity(
            user_email=payload.email,
            user_name="Unknown",
            user_role="unknown",
            action="LOGIN_FAILED",
            details="Invalid email or password attempt",
            status="warn",
        )
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    token, expires_in = db.create_auth_token(user)
    db.log_activity(
        user_email=user["email"],
        user_name=user["full_name"],
        user_role=user["role"],
        action="USER_LOGIN",
        details="Signed in to SalesMate AI",
    )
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
    user: dict[str, Any] = Depends(require_auth),
) -> dict[str, Any]:
    token = _extract_bearer_token(authorization)
    revoked = db.revoke_auth_token(token)
    db.log_activity(
        user_email=user["email"],
        user_name=user["full_name"],
        user_role=user["role"],
        action="USER_LOGOUT",
        details="Signed out and revoked session token",
    )
    return {"logged_out": True, "revoked": revoked}


@app.post("/chat", response_model=ChatResponse)
async def chat_endpoint(
    payload: ChatRequest,
    user: dict[str, Any] = Depends(require_auth),
) -> ChatResponse:
    res = agent.chat(
        message=payload.message,
        session_id=payload.session_id,
        user_email=user["email"],
    )
    tool_names = ", ".join(t.tool_name for t in res.tools_used) or "None"
    preview = payload.message[:110] + ("..." if len(payload.message) > 110 else "")
    db.log_activity(
        user_email=user["email"],
        user_name=user["full_name"],
        user_role=user["role"],
        action="CHAT_MESSAGE",
        details=f'Asked: "{preview}" | Intent: {res.detected_intent} | Tools: {tool_names}',
        session_id=res.session_id,
        status="warn" if res.escalated else ("error" if res.error else "ok"),
    )
    return res


@app.get("/api/products")
async def get_products(_user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    return {"products": db.list_products()}


@app.get("/api/orders")
async def get_orders(_user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    return {"orders": db.list_orders()}


@app.get("/api/tickets")
async def get_tickets(user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    is_owner = user.get("role") == "owner"
    return {"tickets": db.list_tickets(user_email=user["email"], is_owner=is_owner)}


@app.post("/api/tickets")
async def create_ticket_endpoint(
    payload: TicketCreateRequest,
    user: dict[str, Any] = Depends(require_auth),
) -> dict[str, Any]:
    escalated = payload.priority in {"high", "urgent"}
    ticket = db.create_ticket(
        customer_name=payload.customer_name,
        issue_description=payload.issue_description,
        priority=payload.priority,
        escalated=escalated,
        created_by_email=user["email"],
    )
    db.log_activity(
        user_email=user["email"],
        user_name=user["full_name"],
        user_role=user["role"],
        action="TICKET_CREATED",
        details=f"Created {ticket['ticket_id']} ({ticket['priority']}) for {ticket['customer_name']}",
        status="warn" if escalated else "ok",
    )
    return {"ticket": ticket}


@app.get("/api/customers")
async def get_customers(_owner: dict[str, Any] = Depends(require_owner)) -> dict[str, Any]:
    return {"customers": db.list_customers()}


@app.get("/api/sessions")
async def get_sessions(user: dict[str, Any] = Depends(require_auth)) -> dict[str, Any]:
    is_owner = user.get("role") == "owner"
    return {"sessions": db.list_sessions_summary(user_email=user["email"], is_owner=is_owner)}


@app.get("/api/sessions/{session_id}")
async def get_session_messages(
    session_id: str,
    user: dict[str, Any] = Depends(require_auth),
) -> dict[str, Any]:
    if not db.is_session_accessible(session_id, user):
        raise HTTPException(status_code=403, detail="You do not have access to this session.")
    return {
        "session_id": session_id,
        "messages": db.get_session_history(session_id, max_messages=100),
    }


@app.delete("/api/sessions/{session_id}")
async def delete_session(
    session_id: str,
    user: dict[str, Any] = Depends(require_auth),
) -> dict[str, Any]:
    if not db.is_session_accessible(session_id, user):
        raise HTTPException(status_code=403, detail="You do not have permission to clear this session.")
    cleared = db.clear_session(session_id)
    if cleared:
        db.log_activity(
            user_email=user["email"],
            user_name=user["full_name"],
            user_role=user["role"],
            action="SESSION_CLEARED",
            details=f"Cleared session {session_id}",
            session_id=session_id,
        )
    return {"cleared": cleared, "session_id": session_id}


@app.get("/api/analytics")
async def get_analytics(_owner: dict[str, Any] = Depends(require_owner)) -> dict[str, Any]:
    return db.get_analytics_snapshot()


@app.get("/api/database")
async def get_database_overview(_owner: dict[str, Any] = Depends(require_owner)) -> dict[str, Any]:
    return db.get_database_overview()


@app.get("/api/owner/activity")
async def get_owner_activity(_owner: dict[str, Any] = Depends(require_owner)) -> dict[str, Any]:
    return db.get_owner_activity_report(limit=60)


@app.get("/api/prompts")
async def get_prompt_lab_data(_owner: dict[str, Any] = Depends(require_owner)) -> dict[str, Any]:
    cases = load_test_cases()
    last_run = db.get_latest_prompt_evaluation()
    last_run_path = settings.evaluations_dir / "last_run.json"
    if last_run is None and last_run_path.exists():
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
    owner: dict[str, Any] = Depends(require_owner),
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
        db=DatabaseManager(data_dir=settings.data_dir, db_path=":memory:"),
        app_settings=settings,
    )
    db.save_prompt_evaluation(report)
    db.log_activity(
        user_email=owner["email"],
        user_name=owner["full_name"],
        user_role=owner["role"],
        action="PROMPT_EVALUATION_RUN",
        details=f"Evaluated {len(selected_cases)} scenarios via {report.get('model')}",
    )
    last_run_path = settings.evaluations_dir / "last_run.json"
    last_run_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return report
