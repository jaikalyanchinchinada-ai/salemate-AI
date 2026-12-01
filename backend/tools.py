"""Tool schemas, argument validation, and real Python tool implementations."""

from __future__ import annotations

import re
from typing import Any, Optional

from backend.database import DatabaseManager

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PHONE_RE = re.compile(r"^[+\d\s().-]{7,20}$")
_VALID_PRIORITIES = {"low", "medium", "high", "urgent"}

TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "get_product_details",
        "description": (
            "Search the product catalog for specifications, price, stock availability, warranty, "
            "and recommendations by product name, ID, or category keyword."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "product_name": {
                    "type": "string",
                    "description": "Product name, product ID (e.g. PROD-101), or category/keyword (e.g. headphones, laptop).",
                }
            },
            "required": ["product_name"],
        },
    },
    {
        "name": "check_order_status",
        "description": (
            "Look up real-time mock order status, shipping carrier, tracking number, and delivery ETA by order ID."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "order_id": {
                    "type": "string",
                    "description": "The order identifier, e.g. ORD-1002.",
                }
            },
            "required": ["order_id"],
        },
    },
    {
        "name": "create_support_ticket",
        "description": (
            "Create a customer support or human-escalation ticket in local ticket storage. "
            "Use for unresolved complaints, refund requests needing review, delayed orders, or human handoff."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "customer_name": {
                    "type": "string",
                    "description": "Full name of the customer.",
                },
                "issue_description": {
                    "type": "string",
                    "description": "Clear summary of the issue or escalation reason.",
                },
                "priority": {
                    "type": "string",
                    "enum": ["low", "medium", "high", "urgent"],
                    "description": "Ticket priority level.",
                },
            },
            "required": ["customer_name", "issue_description", "priority"],
        },
    },
    {
        "name": "collect_customer_details",
        "description": (
            "Record customer contact details and product/support requirement for sales follow-up or restock notification."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Customer full name."},
                "email": {"type": "string", "description": "Valid customer email address."},
                "phone": {"type": "string", "description": "Customer phone number."},
                "requirement": {
                    "type": "string",
                    "description": "Summary of what the customer is looking for.",
                },
            },
            "required": ["name", "email", "phone", "requirement"],
        },
    },
]


def get_product_details(product_name: str, db: DatabaseManager) -> dict[str, Any]:
    if not isinstance(product_name, str) or not product_name.strip():
        return {
            "success": False,
            "error": "Invalid argument: 'product_name' must be a non-empty string.",
        }

    query = product_name.strip()
    matches = db.find_products(query)
    if not matches:
        all_names = [p["name"] for p in db.list_products()]
        return {
            "success": False,
            "found": False,
            "query": query,
            "message": f"No product found matching '{query}'.",
            "available_catalog": all_names,
        }

    return {
        "success": True,
        "found": True,
        "query": query,
        "count": len(matches),
        "products": matches,
    }


def check_order_status(order_id: str, db: DatabaseManager) -> dict[str, Any]:
    if not isinstance(order_id, str) or not order_id.strip():
        return {
            "success": False,
            "error": "Invalid argument: 'order_id' must be a non-empty string.",
        }

    cleaned_id = order_id.strip().upper()
    order = db.find_order(cleaned_id)
    if not order:
        return {
            "success": False,
            "found": False,
            "order_id": cleaned_id,
            "message": f"Order '{cleaned_id}' was not found. Please verify the order ID (format: ORD-1001).",
        }

    return {
        "success": True,
        "found": True,
        "order": order,
    }


def create_support_ticket(
    customer_name: str,
    issue_description: str,
    priority: str,
    db: DatabaseManager,
) -> dict[str, Any]:
    if not isinstance(customer_name, str) or len(customer_name.strip()) < 2:
        return {
            "success": False,
            "error": "Invalid argument: 'customer_name' must be at least 2 characters.",
        }
    if not isinstance(issue_description, str) or len(issue_description.strip()) < 5:
        return {
            "success": False,
            "error": "Invalid argument: 'issue_description' must be at least 5 characters.",
        }
    if not isinstance(priority, str) or priority.strip().lower() not in _VALID_PRIORITIES:
        return {
            "success": False,
            "error": "Invalid argument: 'priority' must be one of low, medium, high, urgent.",
        }

    prio = priority.strip().lower()
    escalated = prio in {"high", "urgent"} or "human" in issue_description.lower()
    ticket = db.create_ticket(
        customer_name=customer_name,
        issue_description=issue_description,
        priority=prio,
        escalated=escalated,
    )
    return {
        "success": True,
        "message": f"Support ticket {ticket['ticket_id']} created successfully.",
        "ticket": ticket,
    }


def collect_customer_details(
    name: str,
    email: str,
    phone: str,
    requirement: str,
    db: DatabaseManager,
    session_id: Optional[str] = None,
) -> dict[str, Any]:
    if not isinstance(name, str) or len(name.strip()) < 2:
        return {
            "success": False,
            "error": "Invalid argument: 'name' must be at least 2 characters.",
        }
    if not isinstance(email, str) or not _EMAIL_RE.match(email.strip()):
        return {
            "success": False,
            "error": "Invalid argument: 'email' must be a valid email address.",
        }
    if not isinstance(phone, str) or not _PHONE_RE.match(phone.strip()):
        return {
            "success": False,
            "error": "Invalid argument: 'phone' must be a valid phone number (7-20 digits/symbols).",
        }
    if not isinstance(requirement, str) or len(requirement.strip()) < 3:
        return {
            "success": False,
            "error": "Invalid argument: 'requirement' must describe the customer's need.",
        }

    customer = db.save_customer(
        name=name,
        email=email,
        phone=phone,
        requirement=requirement,
        session_id=session_id,
    )
    return {
        "success": True,
        "message": f"Customer details recorded under ID {customer['customer_id']}.",
        "customer": customer,
    }


def execute_tool(
    tool_name: str,
    arguments: Any,
    db: DatabaseManager,
    session_id: Optional[str] = None,
) -> dict[str, Any]:
    """Dispatch a tool call with argument validation and safe error handling."""
    if not isinstance(arguments, dict):
        return {
            "success": False,
            "error": f"Tool '{tool_name}' received malformed arguments (expected JSON object).",
        }

    try:
        if tool_name == "get_product_details":
            return get_product_details(arguments.get("product_name", ""), db=db)
        if tool_name == "check_order_status":
            return check_order_status(arguments.get("order_id", ""), db=db)
        if tool_name == "create_support_ticket":
            return create_support_ticket(
                customer_name=arguments.get("customer_name", ""),
                issue_description=arguments.get("issue_description", ""),
                priority=arguments.get("priority", ""),
                db=db,
            )
        if tool_name == "collect_customer_details":
            return collect_customer_details(
                name=arguments.get("name", ""),
                email=arguments.get("email", ""),
                phone=arguments.get("phone", ""),
                requirement=arguments.get("requirement", ""),
                db=db,
                session_id=session_id,
            )
        return {
            "success": False,
            "error": f"Unknown tool '{tool_name}'.",
        }
    except Exception as exc:  # pragma: no cover - defensive guard
        return {
            "success": False,
            "error": f"Tool execution error in '{tool_name}': {type(exc).__name__}",
        }
