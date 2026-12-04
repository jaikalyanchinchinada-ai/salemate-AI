"""Deterministic agent, tool-calling loop, FastAPI, and 20-scenario tests (0 LLM tokens)."""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient

from backend.agent import SalesMateAgent, detect_intent
from backend.config import Settings, settings
from backend.database import DatabaseManager
from backend.main import app
from backend.prompts import PROMPT_LIBRARY
from evaluations.evaluate import evaluate_prompt_structure, load_test_cases, score_response


def _fake_usage(inp: int = 120, out: int = 45) -> SimpleNamespace:
    return SimpleNamespace(input_tokens=inp, output_tokens=out)


class FakeMessagesAPI:
    """Scripted mock for anthropic.Anthropic().messages."""

    def __init__(self, scripted_responses: list[Any]) -> None:
        self._responses = list(scripted_responses)
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        next_item = self._responses.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        return next_item


class FakeClaudeClient:
    def __init__(self, scripted_responses: list[Any]) -> None:
        self.messages = FakeMessagesAPI(scripted_responses)


@pytest.fixture()
def isolated_db(tmp_path: Path) -> DatabaseManager:
    for fname in ("products.json", "orders.json", "tickets.json"):
        shutil.copy(settings.data_dir / fname, tmp_path / fname)
    return DatabaseManager(data_dir=tmp_path)


def test_twenty_test_scenarios_exist_and_complete() -> None:
    cases = load_test_cases()
    assert len(cases) >= 20
    required_scenarios = {
        "Product inquiry",
        "Product availability",
        "Product recommendation",
        "Order tracking",
        "Invalid order ID",
        "Missing order ID",
        "Refund inquiry",
        "Angry customer",
        "Delayed delivery",
        "Human support request",
        "Missing customer information",
        "Follow-up question",
        "Unknown product",
        "Unrelated question",
        "Repeated question",
        "Tool execution failure",
        "API error",
        "Ambiguous intent",
        "Multiple requests",
        "Prompt injection",
    }
    found_scenarios = {c["scenario"] for c in cases}
    assert required_scenarios.issubset(found_scenarios)


def test_agent_multi_round_tool_calling_and_memory(isolated_db: DatabaseManager) -> None:
    round_1 = SimpleNamespace(
        stop_reason="tool_use",
        usage=_fake_usage(100, 30),
        content=[
            SimpleNamespace(
                type="tool_use",
                id="toolu_01",
                name="check_order_status",
                input={"order_id": "ORD-1002"},
            )
        ],
    )
    round_2 = SimpleNamespace(
        stop_reason="end_turn",
        usage=_fake_usage(180, 50),
        content=[
            SimpleNamespace(
                type="text",
                text="Order ORD-1002 is Shipped via FedEx Priority (Tracking: TRK-889455), ETA 2026-12-03.",
            )
        ],
    )
    round_3_followup = SimpleNamespace(
        stop_reason="end_turn",
        usage=_fake_usage(220, 35),
        content=[
            SimpleNamespace(
                type="text",
                text="Your ORD-1002 shipment is estimated to arrive on 2026-12-03.",
            )
        ],
    )

    fake_client = FakeClaudeClient([round_1, round_2, round_3_followup])
    agent = SalesMateAgent(db=isolated_db, app_settings=settings, client=fake_client)

    res1 = agent.chat("Track my order ORD-1002", session_id="sess-test-1")
    assert res1.detected_intent == "Order tracking"
    assert len(res1.tools_used) == 1
    assert res1.tools_used[0].tool_name == "check_order_status"
    assert res1.tools_used[0].success is True
    assert "TRK-889455" in res1.reply
    assert res1.usage == {"input_tokens": 280, "output_tokens": 80}

    # Turn 2 checks that previous turn is passed in session memory
    res2 = agent.chat("When is it arriving again?", session_id="sess-test-1")
    assert "2026-12-03" in res2.reply
    sent_messages = fake_client.messages.calls[-1]["messages"]
    assert len(sent_messages) == 3  # prior user, prior assistant, current user


def test_agent_multiple_tools_and_escalation(isolated_db: DatabaseManager) -> None:
    round_1 = SimpleNamespace(
        stop_reason="tool_use",
        usage=_fake_usage(),
        content=[
            SimpleNamespace(
                type="tool_use",
                id="toolu_a",
                name="check_order_status",
                input={"order_id": "ORD-1003"},
            ),
            SimpleNamespace(
                type="tool_use",
                id="toolu_b",
                name="create_support_ticket",
                input={
                    "customer_name": "Rohan Mehta",
                    "issue_description": "Urgent human assistance requested for delayed ORD-1003.",
                    "priority": "urgent",
                },
            ),
        ],
    )
    round_2 = SimpleNamespace(
        stop_reason="end_turn",
        usage=_fake_usage(),
        content=[
            SimpleNamespace(
                type="text",
                text="I checked ORD-1003 (Delayed) and created urgent ticket TKT-2003 for a human specialist.",
            )
        ],
    )
    fake_client = FakeClaudeClient([round_1, round_2])
    agent = SalesMateAgent(db=isolated_db, app_settings=settings, client=fake_client)

    resp = agent.chat(
        "My order ORD-1003 is delayed, please escalate to a human representative!",
        session_id="sess-esc",
    )
    assert resp.escalated is True
    assert resp.detected_intent == "Human assistance"
    assert len(resp.tools_used) == 2
    assert all(t.success for t in resp.tools_used)


def test_agent_handles_missing_api_key_and_rate_limit(isolated_db: DatabaseManager) -> None:
    no_key_settings = Settings(
        anthropic_api_key="",
        claude_model=settings.claude_model,
        max_tokens=settings.max_tokens,
        max_history_messages=settings.max_history_messages,
        request_max_chars=settings.request_max_chars,
        max_tool_rounds=settings.max_tool_rounds,
        log_level="INFO",
        base_dir=settings.base_dir,
        data_dir=isolated_db.data_dir,
        evaluations_dir=settings.evaluations_dir,
    )
    agent_no_key = SalesMateAgent(db=isolated_db, app_settings=no_key_settings, client=None)
    missing_resp = agent_no_key.chat("Hello")
    assert missing_resp.error == "MISSING_API_KEY"
    assert "ANTHROPIC_API_KEY" in missing_resp.reply

    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    resp = httpx.Response(429, request=req)
    rate_err = anthropic.RateLimitError("Rate limited", response=resp, body=None)
    agent_rate = SalesMateAgent(
        db=isolated_db,
        app_settings=settings,
        client=FakeClaudeClient([rate_err]),
    )
    rate_resp = agent_rate.chat("Check order ORD-1001")
    assert rate_resp.error == "RATE_LIMIT_ERROR"
    assert "rate limit" in rate_resp.reply.lower()
    assert "sk-ant-" not in rate_resp.reply


def test_intent_detection_covers_all_seven_intents() -> None:
    assert detect_intent("What is the price of AuraPro?", []) == "Product inquiry"
    assert detect_intent("Can you recommend a laptop for coding?", []) == "Product recommendation"
    assert detect_intent("Track ORD-1002 please", []) == "Order tracking"
    assert detect_intent("This arrived broken and is unacceptable!", []) == "Complaint"
    assert detect_intent("When will I get my refund for ORD-1005?", []) == "Refund inquiry"
    assert detect_intent("I need to speak with a human agent", []) == "Human assistance"
    assert detect_intent("Hi, I have a general question", []) == "General support"


def test_prompt_lab_structural_audit_and_scoring() -> None:
    basic_audit = evaluate_prompt_structure(PROMPT_LIBRARY["basic"]["prompt"])
    improved_audit = evaluate_prompt_structure(PROMPT_LIBRARY["improved"]["prompt"])
    assert improved_audit["score"] > basic_audit["score"]

    case = load_test_cases()[0]
    scored = score_response(
        case=case,
        reply="The AuraPro Wireless Headphones cost $199.99, offer 40 hours battery, and include a 2 years warranty.",
        tools_used=[{"tool_name": "get_product_details"}],
        detected_intent="Product inquiry",
    )
    assert scored["accuracy_score"] == 100
    assert scored["tool_match"] is True
    assert scored["hallucination_risk"] == "Low"


def test_fastapi_endpoints_and_auth_integration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.main as main_mod

    for fname in ("products.json", "orders.json", "tickets.json"):
        shutil.copy(settings.data_dir / fname, tmp_path / fname)
    test_db = DatabaseManager(data_dir=tmp_path)
    monkeypatch.setattr(main_mod, "db", test_db)
    monkeypatch.setattr(main_mod, "agent", SalesMateAgent(db=test_db, app_settings=settings))

    client = TestClient(app)

    # Public routes
    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["auth_required"] is True
    assert client.get("/").status_code == 200

    # Protected routes reject unauthenticated requests
    assert client.get("/api/products").status_code == 401
    assert client.post("/chat", json={"message": "hello"}).status_code == 401

    # Direct unverified /register bypass is blocked
    assert (
        client.post(
            "/api/auth/register",
            json={"full_name": "Bypass", "email": "bypass@gmail.com", "password": "Password123"},
        ).status_code
        == 400
    )

    # Without SMTP configured, /send-code fails honestly with 503
    no_smtp_settings = Settings(
        anthropic_api_key=settings.anthropic_api_key,
        claude_model=settings.claude_model,
        max_tokens=settings.max_tokens,
        max_history_messages=settings.max_history_messages,
        request_max_chars=settings.request_max_chars,
        max_tool_rounds=settings.max_tool_rounds,
        log_level="INFO",
        base_dir=settings.base_dir,
        data_dir=tmp_path,
        evaluations_dir=settings.evaluations_dir,
        smtp_user="",
        smtp_password="",
    )
    monkeypatch.setattr(main_mod, "settings", no_smtp_settings)
    no_smtp = client.post(
        "/api/auth/send-code",
        json={"full_name": "QA Tester", "email": "qa.tester@gmail.com", "password": "QaPassword#123"},
    )
    assert no_smtp.status_code == 503

    # Configure mock SMTP settings & capture delivered 6-digit OTP
    sent_codes: list[tuple[str, str]] = []
    smtp_settings = Settings(
        anthropic_api_key=settings.anthropic_api_key,
        claude_model=settings.claude_model,
        max_tokens=settings.max_tokens,
        max_history_messages=settings.max_history_messages,
        request_max_chars=settings.request_max_chars,
        max_tool_rounds=settings.max_tool_rounds,
        log_level="INFO",
        base_dir=settings.base_dir,
        data_dir=tmp_path,
        evaluations_dir=settings.evaluations_dir,
        smtp_user="sender@gmail.com",
        smtp_password="abcd efgh ijkl mnop",
    )
    monkeypatch.setattr(main_mod, "settings", smtp_settings)
    monkeypatch.setattr(main_mod, "verify_email_domain", lambda email: not email.endswith(".invalid"))
    monkeypatch.setattr(
        main_mod,
        "send_verification_email",
        lambda to_email, full_name, code: sent_codes.append((to_email, code)),
    )

    # Validation edge cases on /send-code
    bad_email = client.post(
        "/api/auth/send-code",
        json={"full_name": "Test", "email": "invalid-email", "password": "Password123"},
    )
    assert bad_email.status_code == 422

    bad_domain = client.post(
        "/api/auth/send-code",
        json={"full_name": "Test", "email": "test@nonexistent.invalid", "password": "Password123"},
    )
    assert bad_domain.status_code == 400

    weak_pwd = client.post(
        "/api/auth/send-code",
        json={"full_name": "Test", "email": "qa.tester@gmail.com", "password": "short"},
    )
    assert weak_pwd.status_code == 422

    # Send 6-digit code to Gmail
    send_res = client.post(
        "/api/auth/send-code",
        json={"full_name": "QA Tester", "email": "qa.tester@gmail.com", "password": "QaPassword#123"},
    )
    assert send_res.status_code == 200
    assert len(sent_codes) == 1
    recipient, otp_code = sent_codes[0]
    assert recipient == "qa.tester@gmail.com"
    assert len(otp_code) == 6 and otp_code.isdigit()

    # Wrong code fails cleanly
    wrong_otp = "000000" if otp_code != "000000" else "999999"
    bad_verify = client.post(
        "/api/auth/verify-code",
        json={"email": "qa.tester@gmail.com", "code": wrong_otp},
    )
    assert bad_verify.status_code == 400

    # Correct 6-digit code verifies Gmail and issues bearer token
    reg = client.post(
        "/api/auth/verify-code",
        json={"email": "qa.tester@gmail.com", "code": otp_code},
    )
    assert reg.status_code == 200
    reg_data = reg.json()
    assert reg_data["user"]["email"] == "qa.tester@gmail.com"
    assert reg_data["user"]["email_verified"] is True
    assert reg_data["access_token"]

    # Duplicate email returns 409
    dup = client.post(
        "/api/auth/send-code",
        json={"full_name": "QA Tester", "email": "qa.tester@gmail.com", "password": "QaPassword#123"},
    )
    assert dup.status_code == 409

    # Wrong password returns 401
    bad_login = client.post(
        "/api/auth/login",
        json={"email": "qa.tester@gmail.com", "password": "WrongPassword"},
    )
    assert bad_login.status_code == 401

    # Demo reviewer login works
    demo_login = client.post(
        "/api/auth/login",
        json={"email": settings.demo_user_email, "password": settings.demo_user_password},
    )
    assert demo_login.status_code == 200
    token = demo_login.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["email"] == settings.demo_user_email
    assert me.json()["role"] == "user"

    # Regular customer can access user-scoped routes
    assert client.get("/api/products", headers=headers).status_code == 200
    assert client.get("/api/orders", headers=headers).status_code == 200
    assert client.get("/api/tickets", headers=headers).status_code == 200
    assert client.get("/api/sessions/nonexistent", headers=headers).status_code == 200

    # Regular customer is blocked from owner-only database, leads, analytics, prompts, and activity routes
    assert client.get("/api/customers", headers=headers).status_code == 403
    assert client.get("/api/analytics", headers=headers).status_code == 403
    assert client.get("/api/database", headers=headers).status_code == 403
    assert client.get("/api/owner/activity", headers=headers).status_code == 403
    assert client.get("/api/prompts", headers=headers).status_code == 403
    assert (
        client.post(
            "/api/prompts/compare",
            json={"mode": "deterministic_preview"},
            headers=headers,
        ).status_code
        == 403
    )

    oversized = client.post("/chat", json={"message": "x" * 2001}, headers=headers)
    assert oversized.status_code == 422

    # Logout revokes customer token
    logout = client.post("/api/auth/logout", headers=headers)
    assert logout.status_code == 200
    assert client.get("/api/auth/me", headers=headers).status_code == 401

    # Website Owner login can inspect database, analytics, prompts, and all user activity
    owner_login = client.post(
        "/api/auth/login",
        json={"email": settings.owner_email, "password": settings.owner_password},
    )
    assert owner_login.status_code == 200
    owner_token = owner_login.json()["access_token"]
    owner_headers = {"Authorization": f"Bearer {owner_token}"}

    owner_me = client.get("/api/auth/me", headers=owner_headers)
    assert owner_me.status_code == 200
    assert owner_me.json()["email"] == settings.owner_email
    assert owner_me.json()["role"] == "owner"

    assert client.get("/api/customers", headers=owner_headers).status_code == 200
    assert client.get("/api/analytics", headers=owner_headers).status_code == 200

    db_ov = client.get("/api/database", headers=owner_headers)
    assert db_ov.status_code == 200
    assert db_ov.json()["engine"] == "SQLite 3 (WAL)"
    assert "tool_executions" in db_ov.json()["tables"]
    assert "activity_logs" in db_ov.json()["tables"]

    activity_resp = client.get("/api/owner/activity", headers=owner_headers)
    assert activity_resp.status_code == 200
    action_names = [row["action"] for row in activity_resp.json()["activities"]]
    assert "ACCESS_DENIED" in action_names
    assert "USER_LOGIN" in action_names

    assert client.get("/api/prompts", headers=owner_headers).status_code == 200
    det_compare = client.post(
        "/api/prompts/compare",
        json={"mode": "deterministic_preview"},
        headers=owner_headers,
    )
    assert det_compare.status_code == 200
    assert det_compare.json()["mode"] == "deterministic_preview"

    owner_logout = client.post("/api/auth/logout", headers=owner_headers)
    assert owner_logout.status_code == 200
    assert client.get("/api/auth/me", headers=owner_headers).status_code == 401


class FakeHTTPResponse:
    def __init__(self, status_code: int, payload: dict[str, Any]) -> None:
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict[str, Any]:
        return self._payload


class FakeGeminiHTTPClient:
    """Scripted mock for httpx.Client posting to Gemini REST generateContent."""

    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, headers: dict[str, str], json: dict[str, Any]) -> FakeHTTPResponse:
        self.calls.append({"url": url, "headers": headers, "json": json})
        nxt = self._responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def test_gemini_multi_round_tool_calling_and_errors(isolated_db: DatabaseManager) -> None:
    gemini_settings = Settings(
        anthropic_api_key="",
        claude_model=settings.claude_model,
        max_tokens=settings.max_tokens,
        max_history_messages=settings.max_history_messages,
        request_max_chars=settings.request_max_chars,
        max_tool_rounds=settings.max_tool_rounds,
        log_level="INFO",
        base_dir=settings.base_dir,
        data_dir=isolated_db.data_dir,
        evaluations_dir=settings.evaluations_dir,
        llm_provider="auto",
        gemini_api_key="AIzaFakeTestKey12345",
        gemini_model="gemini-3.5-flash-lite",
    )
    assert gemini_settings.active_provider == "gemini"
    assert gemini_settings.active_model == "gemini-3.5-flash-lite"
    assert gemini_settings.has_api_key is True

    round_1 = FakeHTTPResponse(
        200,
        {
            "usageMetadata": {"promptTokenCount": 90, "candidatesTokenCount": 20},
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [
                            {
                                "functionCall": {
                                    "name": "check_order_status",
                                    "args": {"order_id": "ORD-1002"},
                                }
                            }
                        ],
                    }
                }
            ],
        },
    )
    round_2 = FakeHTTPResponse(
        200,
        {
            "usageMetadata": {"promptTokenCount": 140, "candidatesTokenCount": 35},
            "candidates": [
                {
                    "content": {
                        "role": "model",
                        "parts": [
                            {
                                "text": "Order ORD-1002 is Shipped via FedEx Priority (TRK-889455), ETA 2026-12-03."
                            }
                        ],
                    }
                }
            ],
        },
    )

    mock_http = FakeGeminiHTTPClient([round_1, round_2])
    gem_agent = SalesMateAgent(
        db=isolated_db,
        app_settings=gemini_settings,
        gemini_http_client=mock_http,
    )
    res = gem_agent.chat("Where is ORD-1002?", session_id="gem-sess-1")
    assert res.provider == "gemini"
    assert res.model == "gemini-3.5-flash-lite"
    assert res.detected_intent == "Order tracking"
    assert len(res.tools_used) == 1
    assert res.tools_used[0].tool_name == "check_order_status"
    assert res.tools_used[0].success is True
    assert "TRK-889455" in res.reply
    assert res.usage == {"input_tokens": 230, "output_tokens": 55}

    # Verify x-goog-api-key header was used (not exposed in URL query string)
    assert "key=" not in mock_http.calls[0]["url"]
    assert mock_http.calls[0]["headers"]["x-goog-api-key"] == "AIzaFakeTestKey12345"

    # Rate limit and auth error handling
    err_client = FakeGeminiHTTPClient(
        [
            FakeHTTPResponse(429, {"error": {"message": "Quota exceeded"}}),
            FakeHTTPResponse(403, {"error": {"message": "API key invalid"}}),
        ]
    )
    err_agent = SalesMateAgent(db=isolated_db, app_settings=gemini_settings, gemini_http_client=err_client)
    rate_res = err_agent.chat("Hello")
    assert rate_res.error == "RATE_LIMIT_ERROR"
    auth_res = err_agent.chat("Hello")
    assert auth_res.error == "AUTHENTICATION_ERROR"
    assert "AIza" not in auth_res.reply


@pytest.mark.skipif(
    not settings.has_api_key,
    reason="Live LLM API test skipped because neither ANTHROPIC_API_KEY nor GEMINI_API_KEY is set.",
)
def test_live_llm_api_smoke(isolated_db: DatabaseManager) -> None:
    live_agent = SalesMateAgent(db=isolated_db, app_settings=settings)
    res = live_agent.chat("What is the status of order ORD-1002?", session_id="live-smoke")
    assert res.error is None
    assert any(t.tool_name == "check_order_status" for t in res.tools_used)
    assert "Shipped" in res.reply


def test_https_email_delivery_and_smtp_timeout_diagnostic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import backend.main as main_mod

    for fname in ("products.json", "orders.json", "tickets.json"):
        shutil.copy(settings.data_dir / fname, tmp_path / fname)
    test_db = DatabaseManager(data_dir=tmp_path)
    monkeypatch.setattr(main_mod, "db", test_db)
    monkeypatch.setattr(main_mod, "verify_email_domain", lambda _email: True)

    posted: list[dict[str, Any]] = []

    def fake_post(url: str, **kwargs: Any) -> FakeHTTPResponse:
        posted.append({"url": url, **kwargs})
        return FakeHTTPResponse(200, {"ok": True})

    monkeypatch.setattr(main_mod.httpx, "post", fake_post)

    # 1. Google Apps Script / HTTPS Webhook mode
    webhook_settings = Settings(
        anthropic_api_key="",
        claude_model=settings.claude_model,
        max_tokens=settings.max_tokens,
        max_history_messages=settings.max_history_messages,
        request_max_chars=settings.request_max_chars,
        max_tool_rounds=settings.max_tool_rounds,
        log_level="INFO",
        base_dir=settings.base_dir,
        data_dir=tmp_path,
        evaluations_dir=settings.evaluations_dir,
        email_webhook_url="https://script.google.com/macros/s/test/exec",
        email_webhook_secret="hook-secret",
    )
    assert webhook_settings.email_delivery_mode == "webhook"
    assert webhook_settings.has_smtp_configured is True
    monkeypatch.setattr(main_mod, "settings", webhook_settings)
    main_mod.send_verification_email("user@gmail.com", "Test User", "123456")
    assert posted[-1]["url"] == "https://script.google.com/macros/s/test/exec"
    assert posted[-1]["json"]["code"] == "123456"
    assert posted[-1]["json"]["secret"] == "hook-secret"

    # 2. Brevo HTTPS API mode
    brevo_settings = Settings(
        anthropic_api_key="",
        claude_model=settings.claude_model,
        max_tokens=settings.max_tokens,
        max_history_messages=settings.max_history_messages,
        request_max_chars=settings.request_max_chars,
        max_tool_rounds=settings.max_tool_rounds,
        log_level="INFO",
        base_dir=settings.base_dir,
        data_dir=tmp_path,
        evaluations_dir=settings.evaluations_dir,
        brevo_api_key="xkeysib-fake-test",
        email_from="owner@gmail.com",
    )
    assert brevo_settings.email_delivery_mode == "brevo"
    monkeypatch.setattr(main_mod, "settings", brevo_settings)
    main_mod.send_verification_email("user@gmail.com", "Test User", "654321")
    assert posted[-1]["url"] == "https://api.brevo.com/v3/smtp/email"
    assert posted[-1]["headers"]["api-key"] == "xkeysib-fake-test"

    # 3. SMTP TimeoutError on Render Free returns actionable 502 + logs OTP_FAILED
    smtp_timeout_settings = Settings(
        anthropic_api_key="",
        claude_model=settings.claude_model,
        max_tokens=settings.max_tokens,
        max_history_messages=settings.max_history_messages,
        request_max_chars=settings.request_max_chars,
        max_tool_rounds=settings.max_tool_rounds,
        log_level="INFO",
        base_dir=settings.base_dir,
        data_dir=tmp_path,
        evaluations_dir=settings.evaluations_dir,
        smtp_user="sender@gmail.com",
        smtp_password="abcd efgh ijkl mnop",
    )
    monkeypatch.setattr(main_mod, "settings", smtp_timeout_settings)

    def raise_timeout(*_args: Any, **_kwargs: Any) -> None:
        raise TimeoutError("SMTP port 587 blocked")

    monkeypatch.setattr(main_mod, "send_verification_email", raise_timeout)
    client = TestClient(app)
    resp = client.post(
        "/api/auth/send-code",
        json={"full_name": "Blocked SMTP", "email": "blocked.user@gmail.com", "password": "Password#123"},
    )
    assert resp.status_code == 502
    assert "Render Free blocks SMTP" in resp.json()["detail"]
    report = test_db.get_owner_activity_report(limit=10)
    assert any(a["action"] == "OTP_FAILED" for a in report["activities"])
