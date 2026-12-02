"""Pydantic schemas for SalesMate AI API requests and responses."""

from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field, field_validator


ALLOWED_INTENTS = {
    "Product inquiry",
    "Product recommendation",
    "Order tracking",
    "Complaint",
    "Refund inquiry",
    "General support",
    "Human assistance",
}


class ChatRequest(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000, description="User message")
    session_id: Optional[str] = Field(
        default=None, max_length=64, description="Client session identifier"
    )

    @field_validator("message")
    @classmethod
    def clean_message(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message cannot be empty or whitespace only.")
        return cleaned

    @field_validator("session_id")
    @classmethod
    def clean_session_id(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        cleaned = value.strip()
        return cleaned or None


class ToolExecutionRecord(BaseModel):
    tool_name: str
    arguments: dict[str, Any]
    success: bool
    result: dict[str, Any]
    duration_ms: float
    error: Optional[str] = None


class ChatResponse(BaseModel):
    session_id: str
    reply: str
    detected_intent: str
    tools_used: list[ToolExecutionRecord] = Field(default_factory=list)
    model: str
    provider: str = "anthropic"
    usage: dict[str, int] = Field(default_factory=dict)
    escalated: bool = False
    error: Optional[str] = None


class HealthResponse(BaseModel):
    status: str
    api_key_configured: bool
    provider: str = "anthropic"
    model: str
    active_sessions: int
    products_count: int
    orders_count: int
    tickets_count: int


class TicketCreateRequest(BaseModel):
    customer_name: str = Field(..., min_length=2, max_length=100)
    issue_description: str = Field(..., min_length=5, max_length=1000)
    priority: Literal["low", "medium", "high", "urgent"] = "medium"


class PromptCompareRequest(BaseModel):
    test_case_ids: Optional[list[str]] = None
    custom_input: Optional[str] = Field(default=None, max_length=1500)
    mode: Literal["deterministic_preview", "live_claude", "live"] = "deterministic_preview"
