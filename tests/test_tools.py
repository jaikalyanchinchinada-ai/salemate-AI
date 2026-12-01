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
