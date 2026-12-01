"""Claude AI Agent with real tool calling, session memory, and deterministic intent detection."""

from __future__ import annotations

import time
import uuid
from typing import Any, Optional

import anthropic

from backend.config import Settings, logger, settings
from backend.database import DatabaseManager
from backend.prompts import IMPROVED_SYSTEM_PROMPT
from backend.schemas import ChatResponse, ToolExecutionRecord
from backend.tools import TOOLS_SCHEMA, execute_tool


def detect_intent(
    user_message: str,
    tools_used: list[ToolExecutionRecord],
    reply_text: str = "",
) -> str:
    """Deterministically classify user intent from message signals and executed tools."""
    text = user_message.lower()
    tool_names = [t.tool_name for t in tools_used]

    # Priority 1: Explicit human escalation
    human_keywords = (
        "human",
        "real person",
        "agent",
        "representative",
        "supervisor",
        "manager",
        "talk to someone",
        "speak to someone",
    )
    if any(kw in text for kw in human_keywords):
        return "Human assistance"

    # Priority 2: Refund / return inquiry
    refund_keywords = ("refund", "money back", "return", "reimburse", "chargeback")
    if any(kw in text for kw in refund_keywords):
        return "Refund inquiry"

    # Priority 3: Complaint / anger / delayed delivery dissatisfaction
    complaint_keywords = (
        "angry",
        "furious",
        "terrible",
        "worst",
        "broken",
        "damaged",
        "defective",
        "complaint",
        "unacceptable",
        "late",
        "still not delivered",
        "disappointed",
        "ridiculous",
    )
    if any(kw in text for kw in complaint_keywords):
        return "Complaint"

    # Priority 4: Order tracking
    if "check_order_status" in tool_names or any(
        kw in text for kw in ("order", "track", "tracking", "delivery", "shipped", "eta", "ord-")
    ):
        return "Order tracking"

    # Priority 5: Product recommendation vs inquiry
    recommend_keywords = (
        "recommend",
        "suggest",
        "best for",
        "which one",
        "looking for",
        "need a",
        "budget",
        "compare",
        "alternative",
    )
    if any(kw in text for kw in recommend_keywords):
        return "Product recommendation"

    if "get_product_details" in tool_names or any(
        kw in text
        for kw in (
            "price",
            "spec",
            "specs",
            "stock",
            "available",
            "warranty",
            "battery",
            "product",
            "headphone",
            "laptop",
            "watch",
            "keyboard",
            "webcam",
            "charger",
        )
    ):
        return "Product inquiry"

    # Priority 6: Ticket created without explicit complaint keyword
    if "create_support_ticket" in tool_names and "escalat" in reply_text.lower():
        return "Human assistance"

    return "General support"


def _extract_text(content_blocks: list[Any]) -> str:
    parts: list[str] = []
    for block in content_blocks:
        block_type = getattr(block, "type", None)
        if block_type is None and isinstance(block, dict):
            block_type = block.get("type")
        if block_type == "text":
            text = getattr(block, "text", None)
            if text is None and isinstance(block, dict):
                text = block.get("text", "")
            if text:
                parts.append(text)
    return "\n".join(parts).strip()


def _serialize_blocks(content_blocks: list[Any]) -> list[dict[str, Any]]:
    serialized: list[dict[str, Any]] = []
    for block in content_blocks:
        if isinstance(block, dict):
            serialized.append(block)
        elif hasattr(block, "model_dump"):
            serialized.append(block.model_dump())
        else:
            b_type = getattr(block, "type", "text")
            if b_type == "text":
                serialized.append({"type": "text", "text": getattr(block, "text", "")})
            elif b_type == "tool_use":
                serialized.append(
                    {
                        "type": "tool_use",
                        "id": getattr(block, "id", ""),
                        "name": getattr(block, "name", ""),
                        "input": getattr(block, "input", {}),
                    }
                )
    return serialized


class SalesMateAgent:
    """Orchestrates Claude API conversations, tool loops, and session memory."""

    def __init__(
        self,
        db: DatabaseManager,
        app_settings: Optional[Settings] = None,
        client: Optional[Any] = None,
    ) -> None:
        self.db = db
        self.settings = app_settings or settings
        self._client = client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        return anthropic.Anthropic(api_key=self.settings.anthropic_api_key)

    def chat(
        self,
        message: str,
        session_id: Optional[str] = None,
        system_prompt: Optional[str] = None,
        use_session_memory: bool = True,
    ) -> ChatResponse:
        sid = session_id or f"sess-{uuid.uuid4().hex[:10]}"
        prompt_to_use = system_prompt or IMPROVED_SYSTEM_PROMPT

        if len(message) > self.settings.request_max_chars:
            return ChatResponse(
                session_id=sid,
                reply=(
                    f"Your message exceeds the maximum allowed length of "
                    f"{self.settings.request_max_chars} characters. Please shorten it and try again."
                ),
                detected_intent="General support",
                model=self.settings.claude_model,
                error="Message exceeds request_max_chars limit.",
            )

        if self._client is None and not self.settings.has_api_key:
            intent = detect_intent(message, [])
            return ChatResponse(
                session_id=sid,
                reply=(
                    "Anthropic API key is not configured. Please copy `.env.example` to `.env`, "
                    "set a valid `ANTHROPIC_API_KEY`, and restart the backend server."
                ),
                detected_intent=intent,
                model=self.settings.claude_model,
                error="MISSING_API_KEY",
            )

        history = (
            self.db.get_session_history(sid, self.settings.max_history_messages)
            if use_session_memory
            else []
        )
        messages: list[dict[str, Any]] = history + [{"role": "user", "content": message}]

        tools_used: list[ToolExecutionRecord] = []
        total_input_tokens = 0
        total_output_tokens = 0
        escalated = False

        try:
            client = self._get_client()
            reply_text = ""

            for _round in range(self.settings.max_tool_rounds):
                response = client.messages.create(
                    model=self.settings.claude_model,
                    max_tokens=self.settings.max_tokens,
                    system=prompt_to_use,
                    tools=TOOLS_SCHEMA,
                    messages=messages,
                )

                usage = getattr(response, "usage", None)
                if usage is not None:
                    total_input_tokens += int(getattr(usage, "input_tokens", 0) or 0)
                    total_output_tokens += int(getattr(usage, "output_tokens", 0) or 0)

                content_blocks = list(getattr(response, "content", []) or [])
                tool_use_blocks = [
                    b
                    for b in content_blocks
                    if (getattr(b, "type", None) or (b.get("type") if isinstance(b, dict) else None))
                    == "tool_use"
                ]

                if not tool_use_blocks:
                    reply_text = _extract_text(content_blocks)
                    break

                messages.append({"role": "assistant", "content": _serialize_blocks(content_blocks)})

                tool_results_payload: list[dict[str, Any]] = []
                for block in tool_use_blocks:
                    tool_id = getattr(block, "id", None) or (block.get("id") if isinstance(block, dict) else "")
                    tool_name = getattr(block, "name", None) or (block.get("name") if isinstance(block, dict) else "")
                    tool_input = getattr(block, "input", None)
                    if tool_input is None and isinstance(block, dict):
                        tool_input = block.get("input", {})

                    started = time.perf_counter()
                    result = execute_tool(
                        tool_name=tool_name,
                        arguments=tool_input,
                        db=self.db,
                        session_id=sid,
                    )
                    duration_ms = round((time.perf_counter() - started) * 1000, 2)

                    success = bool(result.get("success", False))
                    if tool_name == "create_support_ticket" and success:
                        ticket_info = result.get("ticket", {})
                        if ticket_info.get("escalated") or ticket_info.get("priority") in {"high", "urgent"}:
                            escalated = True

                    tools_used.append(
                        ToolExecutionRecord(
                            tool_name=tool_name,
                            arguments=tool_input if isinstance(tool_input, dict) else {"raw": str(tool_input)},
                            success=success,
                            result=result,
                            duration_ms=duration_ms,
                            error=result.get("error"),
                        )
                    )

                    import json

                    tool_results_payload.append(
                        {
                            "type": "tool_result",
                            "tool_use_id": tool_id,
                            "content": json.dumps(result),
                            "is_error": not success,
                        }
                    )

                messages.append({"role": "user", "content": tool_results_payload})
            else:
                reply_text = (
                    "I gathered tool updates for your request, but reached the maximum tool-call steps. "
                    "Please let me know if you'd like me to continue or create a support ticket."
                )

            if not reply_text:
                reply_text = "I'm sorry, I couldn't generate a response. Could you please rephrase your request?"

            intent = detect_intent(message, tools_used, reply_text)
            if intent == "Human assistance":
                escalated = True

            usage_dict = {
                "input_tokens": total_input_tokens,
                "output_tokens": total_output_tokens,
            }

            if use_session_memory:
                self.db.append_session_turn(
                    session_id=sid,
                    user_message=message,
                    assistant_reply=reply_text,
                    detected_intent=intent,
                    max_messages=self.settings.max_history_messages,
                )
                self.db.record_chat_metrics(
                    intent=intent,
                    tools_used=[t.model_dump() for t in tools_used],
                    escalated=escalated,
                    usage=usage_dict,
                    had_api_error=False,
                )

            return ChatResponse(
                session_id=sid,
                reply=reply_text,
                detected_intent=intent,
                tools_used=tools_used,
                model=self.settings.claude_model,
                usage=usage_dict,
                escalated=escalated,
            )

        except anthropic.AuthenticationError:
            logger.error("Claude API authentication failed.")
            intent = detect_intent(message, tools_used)
            self.db.record_chat_metrics(intent, [], False, {}, had_api_error=True)
            return ChatResponse(
                session_id=sid,
                reply="Authentication with the Claude API failed. Please verify your ANTHROPIC_API_KEY in `.env`.",
                detected_intent=intent,
                tools_used=tools_used,
                model=self.settings.claude_model,
                error="AUTHENTICATION_ERROR",
            )
        except anthropic.RateLimitError:
            logger.warning("Claude API rate limit reached.")
            intent = detect_intent(message, tools_used)
            self.db.record_chat_metrics(intent, [], False, {}, had_api_error=True)
            return ChatResponse(
                session_id=sid,
                reply="The AI service is currently busy (rate limit reached). Please wait a moment and try again.",
                detected_intent=intent,
                tools_used=tools_used,
                model=self.settings.claude_model,
                error="RATE_LIMIT_ERROR",
            )
        except anthropic.APIConnectionError:
            logger.error("Claude API connection failed.")
            intent = detect_intent(message, tools_used)
            self.db.record_chat_metrics(intent, [], False, {}, had_api_error=True)
            return ChatResponse(
                session_id=sid,
                reply="Unable to reach the Claude API right now. Please check your internet connection and try again.",
                detected_intent=intent,
                tools_used=tools_used,
                model=self.settings.claude_model,
                error="CONNECTION_ERROR",
            )
        except anthropic.APIError as exc:
            logger.error("Claude API returned an error: %s", type(exc).__name__)
            intent = detect_intent(message, tools_used)
            self.db.record_chat_metrics(intent, [], False, {}, had_api_error=True)
            return ChatResponse(
                session_id=sid,
                reply="An AI service error occurred while processing your request. Please try again shortly.",
                detected_intent=intent,
                tools_used=tools_used,
                model=self.settings.claude_model,
                error=f"API_ERROR:{type(exc).__name__}",
            )
        except Exception as exc:
            logger.exception("Unexpected error inside SalesMateAgent.chat: %s", type(exc).__name__)
            intent = detect_intent(message, tools_used)
            self.db.record_chat_metrics(intent, [], False, {}, had_api_error=True)
            return ChatResponse(
                session_id=sid,
                reply="An unexpected error occurred while processing your message. Please try again.",
                detected_intent=intent,
                tools_used=tools_used,
                model=self.settings.claude_model,
                error=f"INTERNAL_ERROR:{type(exc).__name__}",
            )
