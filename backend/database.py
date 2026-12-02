"""Thread-safe JSON mock database and session memory manager."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend.config import settings


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class DatabaseManager:
    """Manages mock JSON datasets, local ticket persistence, sessions, and analytics."""

    def __init__(self, data_dir: Optional[Path] = None) -> None:
        self.data_dir = Path(data_dir) if data_dir else settings.data_dir
        self._lock = threading.RLock()

        self.products_path = self.data_dir / "products.json"
        self.orders_path = self.data_dir / "orders.json"
        self.tickets_path = self.data_dir / "tickets.json"
        self.users_path = self.data_dir / "users.json"

        self._products: list[dict[str, Any]] = self._load_json(self.products_path, [])
        self._orders: list[dict[str, Any]] = self._load_json(self.orders_path, [])
        self._tickets: list[dict[str, Any]] = self._load_json(self.tickets_path, [])
        self._users: list[dict[str, Any]] = self._load_json(self.users_path, [])
        self._auth_tokens: dict[str, dict[str, Any]] = {}
        self._pending_verifications: dict[str, dict[str, Any]] = {}
        self._ensure_demo_user()

        # Session memory: session_id -> list of {role, content}
        self._sessions: dict[str, list[dict[str, Any]]] = {}
        # Session metadata & captured customer profiles
        self._session_meta: dict[str, dict[str, Any]] = {}
        self._customers: list[dict[str, Any]] = [
            {
                "customer_id": "CUST-SAMPLE-01",
                "name": "Aarav Sharma",
                "email": "aarav.sharma@example.com",
                "phone": "+91-98000-11111",
                "requirement": "Noise-cancelling headphones for remote meetings",
                "captured_at": "2026-11-28T09:00:00Z",
                "session_id": "sample-session-1",
                "is_sample": True,
            },
            {
                "customer_id": "CUST-SAMPLE-02",
                "name": "Priya Nair",
                "email": "priya.nair@example.com",
                "phone": "+91-98000-22222",
                "requirement": "Lightweight 14-inch laptop for software development",
                "captured_at": "2026-11-29T12:30:00Z",
                "session_id": "sample-session-2",
                "is_sample": True,
            },
        ]

        self._analytics: dict[str, Any] = {
            "total_chats": 0,
            "total_tool_calls": 0,
            "tool_failures": 0,
            "escalations": 0,
            "api_errors": 0,
            "intent_counts": {},
            "tool_counts": {},
            "total_input_tokens": 0,
            "total_output_tokens": 0,
        }

    @staticmethod
    def _load_json(path: Path, default: Any) -> Any:
        if not path.exists():
            return default
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)

    def _save_tickets(self) -> None:
        self.tickets_path.parent.mkdir(parents=True, exist_ok=True)
        with self.tickets_path.open("w", encoding="utf-8") as f:
            json.dump(self._tickets, f, indent=2)

    # ---- Products ----
    def list_products(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(p) for p in self._products]

    def find_products(self, query: str) -> list[dict[str, Any]]:
        q = query.strip().lower()
        if not q:
            return []
        with self._lock:
            exact = [
                p
                for p in self._products
                if p["id"].lower() == q or p["name"].lower() == q
            ]
            if exact:
                return [dict(p) for p in exact]

            tokens = [t for t in q.replace("-", " ").split() if len(t) > 1]
            scored: list[tuple[int, dict[str, Any]]] = []
            for p in self._products:
                haystack = " ".join(
                    [
                        p["id"],
                        p["name"],
                        p["category"],
                        p["description"],
                        " ".join(p.get("best_for", [])),
                    ]
                ).lower()
                if q in haystack:
                    scored.append((10, p))
                elif tokens:
                    hits = sum(1 for tok in tokens if tok in haystack)
                    if hits > 0:
                        scored.append((hits, p))

            scored.sort(key=lambda item: item[0], reverse=True)
            return [dict(item[1]) for item in scored]

    # ---- Orders ----
    def list_orders(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(o) for o in self._orders]

    def find_order(self, order_id: str) -> Optional[dict[str, Any]]:
        target = order_id.strip().upper()
        if not target:
            return None
        with self._lock:
            for order in self._orders:
                if order["order_id"].upper() == target:
                    return dict(order)
        return None

    # ---- Tickets ----
    def list_tickets(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(t) for t in self._tickets]

    def create_ticket(
        self,
        customer_name: str,
        issue_description: str,
        priority: str = "medium",
        escalated: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            next_num = 2001 + len(self._tickets)
            existing_ids = {t["ticket_id"] for t in self._tickets}
            while f"TKT-{next_num}" in existing_ids:
                next_num += 1
            ticket = {
                "ticket_id": f"TKT-{next_num}",
                "customer_name": customer_name.strip(),
                "issue_description": issue_description.strip(),
                "priority": priority.lower().strip(),
                "status": "open",
                "created_at": _utc_now_iso(),
                "escalated": escalated,
            }
            self._tickets.append(ticket)
            self._save_tickets()
            return dict(ticket)

    # ---- Customers ----
    def list_customers(self) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(c) for c in self._customers]

    def save_customer(
        self,
        name: str,
        email: str,
        phone: str,
        requirement: str,
        session_id: Optional[str] = None,
    ) -> dict[str, Any]:
        with self._lock:
            next_num = len(self._customers) + 1
            record = {
                "customer_id": f"CUST-{next_num:04d}",
                "name": name.strip(),
                "email": email.strip(),
                "phone": phone.strip(),
                "requirement": requirement.strip(),
                "captured_at": _utc_now_iso(),
                "session_id": session_id or "direct",
                "is_sample": False,
            }
            self._customers.append(record)
            if session_id:
                meta = self._session_meta.setdefault(session_id, {})
                meta["customer"] = record
            return dict(record)

    # ---- Sessions ----
    def get_session_history(self, session_id: str, max_messages: int) -> list[dict[str, Any]]:
        with self._lock:
            history = self._sessions.get(session_id, [])
            if len(history) > max_messages:
                history = history[-max_messages:]
                # Ensure history starts with a user message to preserve Anthropic turn structure
                while history and history[0].get("role") != "user":
                    history = history[1:]
            return [dict(msg) for msg in history]

    def append_session_turn(
        self,
        session_id: str,
        user_message: str,
        assistant_reply: str,
        detected_intent: str,
        max_messages: int,
    ) -> None:
        with self._lock:
            history = self._sessions.setdefault(session_id, [])
            history.append({"role": "user", "content": user_message})
            history.append({"role": "assistant", "content": assistant_reply})
            if len(history) > max_messages:
                trimmed = history[-max_messages:]
                while trimmed and trimmed[0].get("role") != "user":
                    trimmed = trimmed[1:]
                self._sessions[session_id] = trimmed

            meta = self._session_meta.setdefault(
                session_id,
                {"created_at": _utc_now_iso(), "turn_count": 0, "last_intent": "General support"},
            )
            meta["turn_count"] = meta.get("turn_count", 0) + 1
            meta["last_intent"] = detected_intent
            meta["updated_at"] = _utc_now_iso()

    def clear_session(self, session_id: str) -> bool:
        with self._lock:
            existed = session_id in self._sessions
            self._sessions.pop(session_id, None)
            self._session_meta.pop(session_id, None)
            return existed

    def list_sessions_summary(self) -> list[dict[str, Any]]:
        with self._lock:
            result = []
            for sid, msgs in self._sessions.items():
                meta = self._session_meta.get(sid, {})
                result.append(
                    {
                        "session_id": sid,
                        "message_count": len(msgs),
                        "turn_count": meta.get("turn_count", len(msgs) // 2),
                        "last_intent": meta.get("last_intent", "General support"),
                        "customer": meta.get("customer"),
                        "updated_at": meta.get("updated_at"),
                    }
                )
            return result

    def active_session_count(self) -> int:
        with self._lock:
            return len(self._sessions)

    # ---- Analytics ----
    def record_chat_metrics(
        self,
        intent: str,
        tools_used: list[dict[str, Any]],
        escalated: bool,
        usage: dict[str, int],
        had_api_error: bool = False,
    ) -> None:
        with self._lock:
            self._analytics["total_chats"] += 1
            if had_api_error:
                self._analytics["api_errors"] += 1
            if escalated:
                self._analytics["escalations"] += 1

            intents = self._analytics["intent_counts"]
            intents[intent] = intents.get(intent, 0) + 1

            tool_counts = self._analytics["tool_counts"]
            for t in tools_used:
                self._analytics["total_tool_calls"] += 1
                name = t.get("tool_name", "unknown")
                tool_counts[name] = tool_counts.get(name, 0) + 1
                if not t.get("success", False):
                    self._analytics["tool_failures"] += 1

            self._analytics["total_input_tokens"] += int(usage.get("input_tokens", 0))
            self._analytics["total_output_tokens"] += int(usage.get("output_tokens", 0))

    def get_analytics_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "total_chats": self._analytics["total_chats"],
                "active_sessions": len(self._sessions),
                "total_tool_calls": self._analytics["total_tool_calls"],
                "tool_failures": self._analytics["tool_failures"],
                "escalations": self._analytics["escalations"],
                "api_errors": self._analytics["api_errors"],
                "intent_counts": dict(self._analytics["intent_counts"]),
                "tool_counts": dict(self._analytics["tool_counts"]),
                "total_input_tokens": self._analytics["total_input_tokens"],
                "total_output_tokens": self._analytics["total_output_tokens"],
                "catalog_size": len(self._products),
                "orders_count": len(self._orders),
                "tickets_count": len(self._tickets),
                "customers_captured": len([c for c in self._customers if not c.get("is_sample")]),
                "sample_customers_count": len([c for c in self._customers if c.get("is_sample")]),
            }

    # ---- Authentication (Salted PBKDF2-SHA256 + Session Tokens) ----
    @staticmethod
    def _hash_password(password: str, salt: str) -> str:
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt.encode("utf-8"),
            120_000,
        )
        return digest.hex()

    def _save_users(self) -> None:
        self.users_path.parent.mkdir(parents=True, exist_ok=True)
        with self.users_path.open("w", encoding="utf-8") as f:
            json.dump(self._users, f, indent=2)

    def _ensure_demo_user(self) -> None:
        with self._lock:
            demo_email = settings.demo_user_email.strip().lower()
            if any(u.get("email") == demo_email for u in self._users):
                return
            salt = secrets.token_hex(16)
            self._users.append(
                {
                    "user_id": "USR-DEMO-01",
                    "full_name": "QA Demo Reviewer",
                    "email": demo_email,
                    "role": "reviewer",
                    "is_demo": True,
                    "salt": salt,
                    "password_hash": self._hash_password(settings.demo_user_password, salt),
                    "created_at": _utc_now_iso(),
                }
            )
            self._save_users()

    @staticmethod
    def _public_user(user: dict[str, Any]) -> dict[str, Any]:
        return {
            "user_id": user["user_id"],
            "full_name": user["full_name"],
            "email": user["email"],
            "role": user.get("role", "user"),
            "is_demo": bool(user.get("is_demo", False)),
            "email_verified": bool(user.get("email_verified", True)),
        }

    def create_pending_verification(
        self,
        full_name: str,
        email: str,
        password: str,
        ttl_seconds: int = 600,
        cooldown_seconds: int = 15,
    ) -> str:
        cleaned_email = email.strip().lower()
        now = time.time()
        with self._lock:
            if any(u.get("email") == cleaned_email for u in self._users):
                raise ValueError("EMAIL_EXISTS")
            existing = self._pending_verifications.get(cleaned_email)
            if existing and (now - existing["last_sent_at"]) < cooldown_seconds:
                wait_s = int(cooldown_seconds - (now - existing["last_sent_at"])) + 1
                raise ValueError(f"RESEND_COOLDOWN:{wait_s}")

            code = f"{secrets.randbelow(900000) + 100000}"
            pwd_salt = secrets.token_hex(16)
            code_salt = secrets.token_hex(16)
            self._pending_verifications[cleaned_email] = {
                "full_name": full_name.strip(),
                "email": cleaned_email,
                "salt": pwd_salt,
                "password_hash": self._hash_password(password, pwd_salt),
                "code_salt": code_salt,
                "code_hash": self._hash_password(code, code_salt),
                "expires_at": now + ttl_seconds,
                "last_sent_at": now,
                "attempts": 0,
            }
            return code

    def clear_pending_verification(self, email: str) -> None:
        cleaned_email = email.strip().lower()
        with self._lock:
            self._pending_verifications.pop(cleaned_email, None)

    def verify_pending_code(self, email: str, code: str) -> dict[str, Any]:
        cleaned_email = email.strip().lower()
        cleaned_code = code.strip()
        now = time.time()
        with self._lock:
            if any(u.get("email") == cleaned_email for u in self._users):
                self._pending_verifications.pop(cleaned_email, None)
                raise ValueError("EMAIL_EXISTS")
            pending = self._pending_verifications.get(cleaned_email)
            if not pending:
                raise ValueError("NO_PENDING_CODE")
            if now > pending["expires_at"]:
                self._pending_verifications.pop(cleaned_email, None)
                raise ValueError("CODE_EXPIRED")
            if pending["attempts"] >= 5:
                self._pending_verifications.pop(cleaned_email, None)
                raise ValueError("TOO_MANY_ATTEMPTS")

            actual_hash = self._hash_password(cleaned_code, pending["code_salt"])
            if not hmac.compare_digest(pending["code_hash"], actual_hash):
                pending["attempts"] += 1
                if pending["attempts"] >= 5:
                    self._pending_verifications.pop(cleaned_email, None)
                    raise ValueError("TOO_MANY_ATTEMPTS")
                raise ValueError("INVALID_CODE")

            self._pending_verifications.pop(cleaned_email, None)
            user = {
                "user_id": f"USR-{len(self._users) + 1:04d}",
                "full_name": pending["full_name"],
                "email": cleaned_email,
                "role": "user",
                "is_demo": False,
                "email_verified": True,
                "salt": pending["salt"],
                "password_hash": pending["password_hash"],
                "created_at": _utc_now_iso(),
            }
            self._users.append(user)
            self._save_users()
            return self._public_user(user)

    def register_user(self, full_name: str, email: str, password: str) -> dict[str, Any]:
        cleaned_email = email.strip().lower()
        with self._lock:
            if any(u.get("email") == cleaned_email for u in self._users):
                raise ValueError("EMAIL_EXISTS")
            salt = secrets.token_hex(16)
            user = {
                "user_id": f"USR-{len(self._users) + 1:04d}",
                "full_name": full_name.strip(),
                "email": cleaned_email,
                "role": "user",
                "is_demo": False,
                "salt": salt,
                "password_hash": self._hash_password(password, salt),
                "created_at": _utc_now_iso(),
            }
            self._users.append(user)
            self._save_users()
            return self._public_user(user)

    def authenticate_user(self, email: str, password: str) -> Optional[dict[str, Any]]:
        cleaned_email = email.strip().lower()
        with self._lock:
            user = next((u for u in self._users if u.get("email") == cleaned_email), None)
            if not user:
                return None
            expected_hash = user.get("password_hash", "")
            actual_hash = self._hash_password(password, user.get("salt", ""))
            if not hmac.compare_digest(expected_hash, actual_hash):
                return None
            return self._public_user(user)

    def create_auth_token(self, user: dict[str, Any], ttl_seconds: int = 28800) -> tuple[str, int]:
        token = secrets.token_urlsafe(32)
        expires_at = time.time() + ttl_seconds
        with self._lock:
            self._auth_tokens[token] = {
                "user": dict(user),
                "expires_at": expires_at,
            }
        return token, ttl_seconds

    def verify_auth_token(self, token: str) -> Optional[dict[str, Any]]:
        if not token:
            return None
        with self._lock:
            entry = self._auth_tokens.get(token)
            if not entry:
                return None
            if time.time() > entry["expires_at"]:
                self._auth_tokens.pop(token, None)
                return None
            return dict(entry["user"])

    def revoke_auth_token(self, token: str) -> bool:
        with self._lock:
            return self._auth_tokens.pop(token, None) is not None
