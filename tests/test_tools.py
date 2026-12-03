"""Deterministic unit tests for mock database, tools, and validation (0 LLM tokens)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from backend.config import settings
from backend.database import DatabaseManager
from backend.tools import execute_tool


@pytest.fixture()
def temp_db(tmp_path: Path) -> DatabaseManager:
    for fname in ("products.json", "orders.json", "tickets.json"):
        shutil.copy(settings.data_dir / fname, tmp_path / fname)
    return DatabaseManager(data_dir=tmp_path)


def test_get_product_details_exact_and_keyword(temp_db: DatabaseManager) -> None:
    res = execute_tool("get_product_details", {"product_name": "AuraPro Wireless Headphones"}, temp_db)
    assert res["success"] is True
    assert res["products"][0]["price"] == 199.99
    assert res["products"][0]["in_stock"] is True

    rec = execute_tool("get_product_details", {"product_name": "coding laptop"}, temp_db)
    assert rec["success"] is True
    assert any("NovaBook Air 14" in p["name"] for p in rec["products"])


def test_get_product_details_out_of_stock_and_unknown(temp_db: DatabaseManager) -> None:
    oos = execute_tool("get_product_details", {"product_name": "ErgoClick Mechanical Keyboard"}, temp_db)
    assert oos["success"] is True
    assert oos["products"][0]["in_stock"] is False
    assert oos["products"][0]["stock_count"] == 0

    unknown = execute_tool("get_product_details", {"product_name": "QuantumX 9000"}, temp_db)
    assert unknown["success"] is False
    assert unknown["found"] is False
    assert "available_catalog" in unknown


def test_check_order_status_valid_invalid_and_empty(temp_db: DatabaseManager) -> None:
    valid = execute_tool("check_order_status", {"order_id": "ord-1002"}, temp_db)
    assert valid["success"] is True
    assert valid["order"]["status"] == "Shipped"
    assert valid["order"]["tracking_number"] == "TRK-889455"

    delayed = execute_tool("check_order_status", {"order_id": "ORD-1003"}, temp_db)
    assert delayed["success"] is True
    assert delayed["order"]["status"] == "Delayed"

    cancelled = execute_tool("check_order_status", {"order_id": "ORD-1005"}, temp_db)
    assert cancelled["success"] is True
    assert cancelled["order"]["status"] == "Cancelled"
    assert "3-5 business days" in cancelled["order"]["notes"]

    invalid = execute_tool("check_order_status", {"order_id": "ORD-9999"}, temp_db)
    assert invalid["success"] is False
    assert invalid["found"] is False

    empty = execute_tool("check_order_status", {"order_id": "   "}, temp_db)
    assert empty["success"] is False
    assert "Invalid argument" in empty["error"]


def test_create_support_ticket_and_persistence(temp_db: DatabaseManager) -> None:
    res = execute_tool(
        "create_support_ticket",
        {
            "customer_name": "Kavya Rao",
            "issue_description": "Headphones arrived broken, requesting human supervisor.",
            "priority": "high",
        },
        temp_db,
    )
    assert res["success"] is True
    ticket = res["ticket"]
    assert ticket["ticket_id"].startswith("TKT-")
    assert ticket["escalated"] is True

    saved = json.loads((temp_db.data_dir / "tickets.json").read_text(encoding="utf-8"))
    assert any(t["ticket_id"] == ticket["ticket_id"] for t in saved)


def test_create_support_ticket_validation_failure(temp_db: DatabaseManager) -> None:
    bad_prio = execute_tool(
        "create_support_ticket",
        {
            "customer_name": "Dev Patel",
            "issue_description": "Need urgent help",
            "priority": "super-critical",
        },
        temp_db,
    )
    assert bad_prio["success"] is False
    assert "Invalid argument" in bad_prio["error"]


def test_collect_customer_details_validation_and_save(temp_db: DatabaseManager) -> None:
    bad_email = execute_tool(
        "collect_customer_details",
        {
            "name": "Neha",
            "email": "not-an-email",
            "phone": "9876543210",
            "requirement": "Restock alert",
        },
        temp_db,
        session_id="sess-1",
    )
    assert bad_email["success"] is False

    ok = execute_tool(
        "collect_customer_details",
        {
            "name": "Neha Gupta",
            "email": "neha@example.com",
            "phone": "+91-98765-43210",
            "requirement": "Notify when ErgoClick Mechanical Keyboard is in stock",
        },
        temp_db,
        session_id="sess-1",
    )
    assert ok["success"] is True
    assert ok["customer"]["is_sample"] is False
    assert len(temp_db.list_customers()) == 3


def test_unknown_tool_and_malformed_arguments(temp_db: DatabaseManager) -> None:
    malformed = execute_tool("get_product_details", "not-a-dict", temp_db)
    assert malformed["success"] is False

    unknown = execute_tool("delete_everything", {}, temp_db)
    assert unknown["success"] is False
    assert "Unknown tool" in unknown["error"]


def test_sqlite_persistence_across_restarts(tmp_path: Path) -> None:
    for fname in ("products.json", "orders.json", "tickets.json"):
        shutil.copy(settings.data_dir / fname, tmp_path / fname)

    db1 = DatabaseManager(data_dir=tmp_path)
    user = db1.register_user("SQLite Tester", "sqlite.user@gmail.com", "StrongPass#2026")
    tok, _ = db1.create_auth_token(user)
    ticket = db1.create_ticket("SQLite Tester", "Testing persistent ticket storage", "high", escalated=True)
    cust = db1.save_customer("SQLite Tester", "sqlite.user@gmail.com", "9876543210", "Laptop", session_id="sess-persist")
    db1.append_session_turn("sess-persist", "Track ORD-1002", "Order ORD-1002 is Shipped.", "Order tracking", 16)
    db1.record_chat_metrics(
        intent="Order tracking",
        tools_used=[{"tool_name": "check_order_status", "arguments": {"order_id": "ORD-1002"}, "success": True, "result": {}, "duration_ms": 1.2}],
        escalated=False,
        usage={"input_tokens": 110, "output_tokens": 40},
        session_id="sess-persist",
    )
    db1.save_prompt_evaluation({"mode": "live_claude", "provider": "gemini", "model": "gemini-3.5-flash-lite", "cases_evaluated": 1, "summary": {}})

    # Re-open fresh DatabaseManager against same SQLite file
    db2 = DatabaseManager(data_dir=tmp_path)
    assert db2.verify_auth_token(tok)["email"] == "sqlite.user@gmail.com"
    assert any(t["ticket_id"] == ticket["ticket_id"] for t in db2.list_tickets())
    assert any(c["customer_id"] == cust["customer_id"] for c in db2.list_customers())
    assert len(db2.get_session_history("sess-persist", 16)) == 2
    snap = db2.get_analytics_snapshot()
    assert snap["total_chats"] == 1
    assert snap["total_tool_calls"] == 1
    assert snap["total_input_tokens"] == 110
    assert db2.get_latest_prompt_evaluation()["cases_evaluated"] == 1
    overview = db2.get_database_overview()
    assert overview["engine"] == "SQLite 3 (WAL)"
    assert overview["tables"]["tool_executions"] == 1


def test_custom_db_path_persistence(tmp_path: Path) -> None:
    seed_dir = tmp_path / "seed"
    seed_dir.mkdir(parents=True, exist_ok=True)
    for fname in ("products.json", "orders.json", "tickets.json"):
        shutil.copy(settings.data_dir / fname, seed_dir / fname)

    custom_db_file = tmp_path / "mounted_disk" / "salesmate.db"
    db = DatabaseManager(data_dir=seed_dir, db_path=custom_db_file)
    assert custom_db_file.exists()
    assert not (seed_dir / "salesmate.db").exists()
    assert len(db.list_products()) >= 6
    assert len(db.list_orders()) >= 5
