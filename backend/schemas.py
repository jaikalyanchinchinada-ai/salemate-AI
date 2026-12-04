"""Pydantic schemas for SalesMate AI API requests and responses."""

from __future__ import annotations

import re
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field, field_validator

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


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
    auth_required: bool = True
    smtp_configured: bool = False
    email_delivery_mode: str = "none"
    active_sessions: int
    products_count: int
    orders_count: int
    tickets_count: int


class AuthRegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=80)
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("full_name")
    @classmethod
    def clean_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Full name must be at least 2 characters.")
        return cleaned

    @field_validator("email")
    @classmethod
    def clean_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("Please enter a valid email address (e.g. name@gmail.com).")
        return cleaned


class AuthLoginRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def clean_login_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("Please enter a valid email address.")
        return cleaned


class AuthUserInfo(BaseModel):
    user_id: str
    full_name: str
    email: str
    role: str = "user"
    is_demo: bool = False
    email_verified: bool = True


class AuthSendCodeRequest(BaseModel):
    full_name: str = Field(..., min_length=2, max_length=80)
    email: str = Field(..., min_length=5, max_length=120)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("full_name")
    @classmethod
    def clean_send_name(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 2:
            raise ValueError("Full name must be at least 2 characters.")
        return cleaned

    @field_validator("email")
    @classmethod
    def clean_send_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("Please enter a valid email address (e.g. name@gmail.com).")
        return cleaned


class AuthSendCodeResponse(BaseModel):
    sent: bool
    email: str
    expires_in_seconds: int
    message: str


class AuthVerifyCodeRequest(BaseModel):
    email: str = Field(..., min_length=5, max_length=120)
    code: str = Field(..., min_length=6, max_length=6)

    @field_validator("email")
    @classmethod
    def clean_verify_email(cls, value: str) -> str:
        cleaned = value.strip().lower()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("Please enter a valid email address.")
        return cleaned

    @field_validator("code")
    @classmethod
    def clean_code(cls, value: str) -> str:
        cleaned = value.strip()
        if not re.fullmatch(r"\d{6}", cleaned):
            raise ValueError("Verification code must be a 6-digit number.")
        return cleaned


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: int
    user: AuthUserInfo


class TicketCreateRequest(BaseModel):
    customer_name: str = Field(..., min_length=2, max_length=100)
    issue_description: str = Field(..., min_length=5, max_length=1000)
    priority: Literal["low", "medium", "high", "urgent"] = "medium"


class PromptCompareRequest(BaseModel):
    test_case_ids: Optional[list[str]] = None
    custom_input: Optional[str] = Field(default=None, max_length=1500)
    mode: Literal["deterministic_preview", "live_claude", "live"] = "deterministic_preview"
