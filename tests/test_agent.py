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


def test_fastapi_endpoints_integration() -> None:
    client = TestClient(app)

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    assert client.get("/").status_code == 200
    assert client.get("/api/products").status_code == 200
    assert client.get("/api/orders").status_code == 200
    assert client.get("/api/tickets").status_code == 200
    assert client.get("/api/customers").status_code == 200
    assert client.get("/api/analytics").status_code == 200
    assert client.get("/api/prompts").status_code == 200

    det_compare = client.post("/api/prompts/compare", json={"mode": "deterministic_preview"})
    assert det_compare.status_code == 200
    assert det_compare.json()["mode"] == "deterministic_preview"

    oversized = client.post("/chat", json={"message": "x" * 2001})
    assert oversized.status_code == 422


@pytest.mark.skipif(
    not os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_API_KEY") == "your_anthropic_api_key_here",
    reason="Live Claude API test skipped because ANTHROPIC_API_KEY is not set.",
)
def test_live_claude_api_smoke(isolated_db: DatabaseManager) -> None:
    live_agent = SalesMateAgent(db=isolated_db, app_settings=settings)
    res = live_agent.chat("What is the status of order ORD-1002?", session_id="live-smoke")
    assert res.error is None
    assert any(t.tool_name == "check_order_status" for t in res.tools_used)
    assert "Shipped" in res.reply
