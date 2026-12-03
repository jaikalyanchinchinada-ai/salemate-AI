"""Thread-safe SQLite database and JSON seed manager storing all SalesMate AI data persistently."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from backend.config import settings


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


class DatabaseManager:
    """Persists products, orders, tickets, customers, users, auth tokens, sessions, tool logs, analytics, and evaluations in SQLite."""

    _ALL_TABLES = (
        "products",
        "orders",
        "tickets",
        "customers",
        "users",
        "auth_tokens",
        "pending_verifications",
        "sessions",
        "session_messages",
        "tool_executions",
        "analytics_events",
        "prompt_evaluations",
        "activity_logs",
    )

    def __init__(
        self,
        data_dir: Optional[Path] = None,
        db_path: Optional[Path | str] = None,
    ) -> None:
        self.data_dir = Path(data_dir) if data_dir else settings.data_dir
        self._lock = threading.RLock()

        self.products_path = self.data_dir / "products.json"
        self.orders_path = self.data_dir / "orders.json"
        self.tickets_path = self.data_dir / "tickets.json"
        self.users_path = self.data_dir / "users.json"

        if db_path == ":memory:":
            self.db_path: Path | str = ":memory:"
            self._conn = sqlite3.connect(":memory:", check_same_thread=False)
        else:
            target_db = Path(db_path) if db_path else (self.data_dir / "salesmate.db")
            target_db.parent.mkdir(parents=True, exist_ok=True)
            self.db_path = target_db
            self._conn = sqlite3.connect(str(target_db), check_same_thread=False)

        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._seed_initial_data()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            if self.db_path != ":memory:":
                cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA foreign_keys=ON;")
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS products (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    price REAL NOT NULL,
                    currency TEXT NOT NULL,
                    in_stock INTEGER NOT NULL,
                    stock_count INTEGER NOT NULL,
                    rating REAL NOT NULL,
                    warranty TEXT NOT NULL,
                    description TEXT NOT NULL,
                    specs_json TEXT NOT NULL,
                    best_for_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS orders (
                    order_id TEXT PRIMARY KEY,
                    customer_name TEXT NOT NULL,
                    product_id TEXT NOT NULL,
                    product_name TEXT NOT NULL,
                    quantity INTEGER NOT NULL,
                    total_amount REAL NOT NULL,
                    status TEXT NOT NULL,
                    order_date TEXT NOT NULL,
                    estimated_delivery TEXT,
                    delivered_date TEXT,
                    tracking_number TEXT,
                    shipping_carrier TEXT,
                    notes TEXT
                );

                CREATE TABLE IF NOT EXISTS tickets (
                    ticket_id TEXT PRIMARY KEY,
                    customer_name TEXT NOT NULL,
                    issue_description TEXT NOT NULL,
                    priority TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    escalated INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS customers (
                    customer_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL,
                    phone TEXT NOT NULL,
                    requirement TEXT NOT NULL,
                    captured_at TEXT NOT NULL,
                    session_id TEXT NOT NULL,
                    is_sample INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    full_name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    role TEXT NOT NULL,
                    is_demo INTEGER NOT NULL DEFAULT 0,
                    email_verified INTEGER NOT NULL DEFAULT 1,
                    salt TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS auth_tokens (
                    token TEXT PRIMARY KEY,
                    user_json TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS pending_verifications (
                    email TEXT PRIMARY KEY,
                    full_name TEXT NOT NULL,
                    salt TEXT NOT NULL,
                    password_hash TEXT NOT NULL,
                    code_salt TEXT NOT NULL,
                    code_hash TEXT NOT NULL,
                    expires_at REAL NOT NULL,
                    last_sent_at REAL NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS sessions (
                    session_id TEXT PRIMARY KEY,
                    turn_count INTEGER NOT NULL DEFAULT 0,
                    last_intent TEXT NOT NULL DEFAULT 'General support',
                    customer_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS session_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (session_id) REFERENCES sessions(session_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS tool_executions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT,
                    tool_name TEXT NOT NULL,
                    arguments_json TEXT NOT NULL,
                    success INTEGER NOT NULL,
                    result_json TEXT NOT NULL,
                    duration_ms REAL NOT NULL,
                    error TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS analytics_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id TEXT,
                    intent TEXT NOT NULL,
                    escalated INTEGER NOT NULL DEFAULT 0,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    had_api_error INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS prompt_evaluations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    mode TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT NOT NULL,
                    cases_evaluated INTEGER NOT NULL,
                    summary_json TEXT NOT NULL,
                    report_json TEXT NOT NULL,
                    executed_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS activity_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_email TEXT NOT NULL,
                    user_name TEXT NOT NULL,
                    user_role TEXT NOT NULL,
                    action TEXT NOT NULL,
                    details TEXT NOT NULL,
                    session_id TEXT,
                    status TEXT NOT NULL DEFAULT 'ok',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_session_messages_sid ON session_messages(session_id, id);
                CREATE INDEX IF NOT EXISTS idx_tool_executions_name ON tool_executions(tool_name);
                CREATE INDEX IF NOT EXISTS idx_analytics_intent ON analytics_events(intent);
                CREATE INDEX IF NOT EXISTS idx_activity_logs_time ON activity_logs(id DESC);
                """
            )
            self._ensure_column("tickets", "created_by_email", "TEXT")
            self._ensure_column("sessions", "user_email", "TEXT")
            self._ensure_column("tool_executions", "user_email", "TEXT")
            self._ensure_column("analytics_events", "user_email", "TEXT")
            self._conn.commit()

    def _ensure_column(self, table_name: str, column_name: str, col_def: str) -> None:
        cols = {
            row["name"]
            for row in self._conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        }
        if column_name not in cols:
            self._conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {col_def}")

    @staticmethod
    def _load_json(path: Path, default: Any) -> Any:
        if not path.exists():
            return default
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)

    def _table_empty(self, table_name: str) -> bool:
        row = self._conn.execute(f"SELECT COUNT(*) AS cnt FROM {table_name}").fetchone()
        return (row["cnt"] if row else 0) == 0

    def _seed_initial_data(self) -> None:
        with self._lock:
            cur = self._conn.cursor()

            if self._table_empty("products"):
                for p in self._load_json(self.products_path, []):
                    cur.execute(
                        """
                        INSERT OR IGNORE INTO products (
                            id, name, category, price, currency, in_stock, stock_count,
                            rating, warranty, description, specs_json, best_for_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            p["id"],
                            p["name"],
                            p["category"],
                            float(p["price"]),
                            p.get("currency", "USD"),
                            int(bool(p.get("in_stock", True))),
                            int(p.get("stock_count", 0)),
                            float(p.get("rating", 0.0)),
                            p.get("warranty", ""),
                            p.get("description", ""),
                            json.dumps(p.get("specs", {})),
                            json.dumps(p.get("best_for", [])),
                        ),
                    )

            if self._table_empty("orders"):
                for o in self._load_json(self.orders_path, []):
                    cur.execute(
                        """
                        INSERT OR IGNORE INTO orders (
                            order_id, customer_name, product_id, product_name, quantity,
                            total_amount, status, order_date, estimated_delivery,
                            delivered_date, tracking_number, shipping_carrier, notes
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            o["order_id"],
                            o["customer_name"],
                            o["product_id"],
                            o["product_name"],
                            int(o.get("quantity", 1)),
                            float(o.get("total_amount", 0.0)),
                            o["status"],
                            o["order_date"],
                            o.get("estimated_delivery"),
                            o.get("delivered_date"),
                            o.get("tracking_number"),
                            o.get("shipping_carrier"),
                            o.get("notes"),
                        ),
                    )

            if self._table_empty("tickets"):
                for t in self._load_json(self.tickets_path, []):
                    cur.execute(
                        """
                        INSERT OR IGNORE INTO tickets (
                            ticket_id, customer_name, issue_description, priority,
                            status, created_at, escalated
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            t["ticket_id"],
                            t["customer_name"],
                            t["issue_description"],
                            t.get("priority", "medium"),
                            t.get("status", "open"),
                            t.get("created_at", _utc_now_iso()),
                            int(bool(t.get("escalated", False))),
                        ),
                    )

            if self._table_empty("customers"):
                sample_customers = [
                    (
                        "CUST-SAMPLE-01",
                        "Aarav Sharma",
                        "aarav.sharma@example.com",
                        "+91-98000-11111",
                        "Noise-cancelling headphones for remote meetings",
                        "2026-11-28T09:00:00Z",
                        "sample-session-1",
                        1,
                    ),
                    (
                        "CUST-SAMPLE-02",
                        "Priya Nair",
                        "priya.nair@example.com",
                        "+91-98000-22222",
                        "Lightweight 14-inch laptop for software development",
                        "2026-11-29T12:30:00Z",
                        "sample-session-2",
                        1,
                    ),
                ]
                cur.executemany(
                    """
                    INSERT OR IGNORE INTO customers (
                        customer_id, name, email, phone, requirement,
                        captured_at, session_id, is_sample
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    sample_customers,
                )

            # Migrate existing local users.json entries (if any) into SQLite
            for u in self._load_json(self.users_path, []):
                cur.execute(
                    """
                    INSERT OR IGNORE INTO users (
                        user_id, full_name, email, role, is_demo, email_verified,
                        salt, password_hash, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        u["user_id"],
                        u["full_name"],
                        u["email"].strip().lower(),
                        u.get("role", "user"),
                        int(bool(u.get("is_demo", False))),
                        int(bool(u.get("email_verified", True))),
                        u["salt"],
                        u["password_hash"],
                        u.get("created_at", _utc_now_iso()),
                    ),
                )

            self._conn.commit()
            self._ensure_demo_user()
            self._ensure_owner_user()

    @staticmethod
    def _row_to_product(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "name": row["name"],
            "category": row["category"],
            "price": row["price"],
            "currency": row["currency"],
            "in_stock": bool(row["in_stock"]),
            "stock_count": row["stock_count"],
            "rating": row["rating"],
            "warranty": row["warranty"],
            "description": row["description"],
            "specs": json.loads(row["specs_json"]),
            "best_for": json.loads(row["best_for_json"]),
        }

    @staticmethod
    def _row_to_order(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "order_id": row["order_id"],
            "customer_name": row["customer_name"],
            "product_id": row["product_id"],
            "product_name": row["product_name"],
            "quantity": row["quantity"],
            "total_amount": row["total_amount"],
            "status": row["status"],
            "order_date": row["order_date"],
            "estimated_delivery": row["estimated_delivery"],
            "delivered_date": row["delivered_date"],
            "tracking_number": row["tracking_number"],
            "shipping_carrier": row["shipping_carrier"],
            "notes": row["notes"],
        }

    @staticmethod
    def _row_to_ticket(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "ticket_id": row["ticket_id"],
            "customer_name": row["customer_name"],
            "issue_description": row["issue_description"],
            "priority": row["priority"],
            "status": row["status"],
            "created_at": row["created_at"],
            "escalated": bool(row["escalated"]),
            "created_by_email": row["created_by_email"] if "created_by_email" in row.keys() else None,
        }

    @staticmethod
    def _row_to_customer(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "customer_id": row["customer_id"],
            "name": row["name"],
            "email": row["email"],
            "phone": row["phone"],
            "requirement": row["requirement"],
            "captured_at": row["captured_at"],
            "session_id": row["session_id"],
            "is_sample": bool(row["is_sample"]),
        }

    def _save_tickets_json_mirror(self) -> None:
        if self.db_path == ":memory:":
            return
        self.tickets_path.parent.mkdir(parents=True, exist_ok=True)
        tickets = self.list_tickets()
        with self.tickets_path.open("w", encoding="utf-8") as f:
            json.dump(tickets, f, indent=2)

    # ---- Products ----
    def list_products(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM products ORDER BY id").fetchall()
            return [self._row_to_product(r) for r in rows]

    def find_products(self, query: str) -> list[dict[str, Any]]:
        q = query.strip().lower()
        if not q:
            return []
        with self._lock:
            products = self.list_products()
            exact = [p for p in products if p["id"].lower() == q or p["name"].lower() == q]
            if exact:
                return exact

            tokens = [t for t in q.replace("-", " ").split() if len(t) > 1]
            scored: list[tuple[int, dict[str, Any]]] = []
            for p in products:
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
            return [item[1] for item in scored]

    # ---- Orders ----
    def list_orders(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM orders ORDER BY order_id").fetchall()
            return [self._row_to_order(r) for r in rows]

    def find_order(self, order_id: str) -> Optional[dict[str, Any]]:
        target = order_id.strip().upper()
        if not target:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM orders WHERE UPPER(order_id) = ?", (target,)
            ).fetchone()
            return self._row_to_order(row) if row else None

    # ---- Tickets ----
    def list_tickets(
        self,
        user_email: Optional[str] = None,
        is_owner: bool = True,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if is_owner or not user_email:
                rows = self._conn.execute("SELECT * FROM tickets ORDER BY ticket_id").fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM tickets WHERE LOWER(created_by_email) = ? ORDER BY ticket_id",
                    (user_email.strip().lower(),),
                ).fetchall()
            return [self._row_to_ticket(r) for r in rows]

    def create_ticket(
        self,
        customer_name: str,
        issue_description: str,
        priority: str = "medium",
        escalated: bool = False,
        created_by_email: Optional[str] = None,
    ) -> dict[str, Any]:
        with self._lock:
            existing_rows = self._conn.execute("SELECT ticket_id FROM tickets").fetchall()
            existing_ids = {r["ticket_id"] for r in existing_rows}
            next_num = 2001 + len(existing_ids)
            while f"TKT-{next_num}" in existing_ids:
                next_num += 1
            ticket = {
                "ticket_id": f"TKT-{next_num}",
                "customer_name": customer_name.strip(),
                "issue_description": issue_description.strip(),
                "priority": priority.lower().strip(),
                "status": "open",
                "created_at": _utc_now_iso(),
                "escalated": bool(escalated),
                "created_by_email": created_by_email.strip().lower() if created_by_email else None,
            }
            self._conn.execute(
                """
                INSERT INTO tickets (
                    ticket_id, customer_name, issue_description, priority,
                    status, created_at, escalated, created_by_email
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ticket["ticket_id"],
                    ticket["customer_name"],
                    ticket["issue_description"],
                    ticket["priority"],
                    ticket["status"],
                    ticket["created_at"],
                    int(ticket["escalated"]),
                    ticket["created_by_email"],
                ),
            )
            self._conn.commit()
            self._save_tickets_json_mirror()
            return ticket

    # ---- Customers ----
    def list_customers(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM customers ORDER BY captured_at, customer_id").fetchall()
            return [self._row_to_customer(r) for r in rows]

    def save_customer(
        self,
        name: str,
        email: str,
        phone: str,
        requirement: str,
        session_id: Optional[str] = None,
    ) -> dict[str, Any]:
        with self._lock:
            count_row = self._conn.execute("SELECT COUNT(*) AS cnt FROM customers").fetchone()
            next_num = (count_row["cnt"] if count_row else 0) + 1
            cid = f"CUST-{next_num:04d}"
            while self._conn.execute(
                "SELECT 1 FROM customers WHERE customer_id = ?", (cid,)
            ).fetchone():
                next_num += 1
                cid = f"CUST-{next_num:04d}"

            record = {
                "customer_id": cid,
                "name": name.strip(),
                "email": email.strip(),
                "phone": phone.strip(),
                "requirement": requirement.strip(),
                "captured_at": _utc_now_iso(),
                "session_id": session_id or "direct",
                "is_sample": False,
            }
            self._conn.execute(
                """
                INSERT INTO customers (
                    customer_id, name, email, phone, requirement,
                    captured_at, session_id, is_sample
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["customer_id"],
                    record["name"],
                    record["email"],
                    record["phone"],
                    record["requirement"],
                    record["captured_at"],
                    record["session_id"],
                    0,
                ),
            )
            if session_id:
                now = _utc_now_iso()
                self._conn.execute(
                    """
                    INSERT INTO sessions (session_id, turn_count, last_intent, customer_id, created_at, updated_at)
                    VALUES (?, 0, 'General support', ?, ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET customer_id = excluded.customer_id, updated_at = excluded.updated_at
                    """,
                    (session_id, record["customer_id"], now, now),
                )
            self._conn.commit()
            return record

    # ---- Sessions & Messages ----
    def get_session_history(self, session_id: str, max_messages: int) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT role, content FROM session_messages WHERE session_id = ? ORDER BY id ASC",
                (session_id,),
            ).fetchall()
            history = [{"role": r["role"], "content": r["content"]} for r in rows]
            if len(history) > max_messages:
                history = history[-max_messages:]
                while history and history[0].get("role") != "user":
                    history = history[1:]
            return history

    def append_session_turn(
        self,
        session_id: str,
        user_message: str,
        assistant_reply: str,
        detected_intent: str,
        max_messages: int,
        user_email: Optional[str] = None,
    ) -> None:
        now = _utc_now_iso()
        cleaned_email = user_email.strip().lower() if user_email else None
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO sessions (session_id, turn_count, last_intent, user_email, created_at, updated_at)
                VALUES (?, 1, ?, ?, ?, ?)
                ON CONFLICT(session_id) DO UPDATE SET
                    turn_count = sessions.turn_count + 1,
                    last_intent = excluded.last_intent,
                    user_email = COALESCE(sessions.user_email, excluded.user_email),
                    updated_at = excluded.updated_at
                """,
                (session_id, detected_intent, cleaned_email, now, now),
            )
            self._conn.execute(
                "INSERT INTO session_messages (session_id, role, content, created_at) VALUES (?, 'user', ?, ?)",
                (session_id, user_message, now),
            )
            self._conn.execute(
                "INSERT INTO session_messages (session_id, role, content, created_at) VALUES (?, 'assistant', ?, ?)",
                (session_id, assistant_reply, now),
            )
            self._conn.commit()

    def is_session_accessible(self, session_id: str, user: dict[str, Any]) -> bool:
        if user.get("role") == "owner":
            return True
        with self._lock:
            row = self._conn.execute(
                "SELECT user_email FROM sessions WHERE session_id = ?", (session_id,)
            ).fetchone()
            if not row or not row["user_email"]:
                return True
            return row["user_email"].lower() == (user.get("email") or "").lower()

    def clear_session(self, session_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def list_sessions_summary(
        self,
        user_email: Optional[str] = None,
        is_owner: bool = True,
    ) -> list[dict[str, Any]]:
        with self._lock:
            if is_owner or not user_email:
                rows = self._conn.execute(
                    """
                    SELECT s.session_id, s.turn_count, s.last_intent, s.customer_id, s.user_email, s.updated_at,
                           (SELECT COUNT(*) FROM session_messages m WHERE m.session_id = s.session_id) AS message_count
                    FROM sessions s
                    ORDER BY s.updated_at DESC
                    """
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT s.session_id, s.turn_count, s.last_intent, s.customer_id, s.user_email, s.updated_at,
                           (SELECT COUNT(*) FROM session_messages m WHERE m.session_id = s.session_id) AS message_count
                    FROM sessions s
                    WHERE LOWER(s.user_email) = ?
                    ORDER BY s.updated_at DESC
                    """,
                    (user_email.strip().lower(),),
                ).fetchall()
            result = []
            for r in rows:
                customer = None
                if r["customer_id"]:
                    crow = self._conn.execute(
                        "SELECT * FROM customers WHERE customer_id = ?", (r["customer_id"],)
                    ).fetchone()
                    if crow:
                        customer = self._row_to_customer(crow)
                result.append(
                    {
                        "session_id": r["session_id"],
                        "message_count": r["message_count"],
                        "turn_count": r["turn_count"],
                        "last_intent": r["last_intent"],
                        "user_email": r["user_email"],
                        "customer": customer,
                        "updated_at": r["updated_at"],
                    }
                )
            return result

    def active_session_count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM sessions").fetchone()
            return int(row["cnt"] if row else 0)

    # ---- Analytics & Tool Logs ----
    def record_chat_metrics(
        self,
        intent: str,
        tools_used: list[dict[str, Any]],
        escalated: bool,
        usage: dict[str, int],
        had_api_error: bool = False,
        session_id: Optional[str] = None,
        user_email: Optional[str] = None,
    ) -> None:
        now = _utc_now_iso()
        cleaned_email = user_email.strip().lower() if user_email else None
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO analytics_events (
                    session_id, intent, escalated, input_tokens, output_tokens, had_api_error, user_email, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    intent,
                    int(bool(escalated)),
                    int(usage.get("input_tokens", 0) or 0),
                    int(usage.get("output_tokens", 0) or 0),
                    int(bool(had_api_error)),
                    cleaned_email,
                    now,
                ),
            )

            for t in tools_used:
                self._conn.execute(
                    """
                    INSERT INTO tool_executions (
                        session_id, tool_name, arguments_json, success, result_json, duration_ms, error, user_email, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        t.get("tool_name", "unknown"),
                        json.dumps(t.get("arguments", {})),
                        int(bool(t.get("success", False))),
                        json.dumps(t.get("result", {})),
                        float(t.get("duration_ms", 0.0) or 0.0),
                        t.get("error"),
                        cleaned_email,
                        now,
                    ),
                )
            self._conn.commit()

    def get_analytics_snapshot(self) -> dict[str, Any]:
        with self._lock:
            agg = self._conn.execute(
                """
                SELECT COUNT(*) AS total_chats,
                       COALESCE(SUM(escalated), 0) AS escalations,
                       COALESCE(SUM(had_api_error), 0) AS api_errors,
                       COALESCE(SUM(input_tokens), 0) AS total_input_tokens,
                       COALESCE(SUM(output_tokens), 0) AS total_output_tokens
                FROM analytics_events
                """
            ).fetchone()

            intent_rows = self._conn.execute(
                "SELECT intent, COUNT(*) AS cnt FROM analytics_events GROUP BY intent"
            ).fetchall()
            intent_counts = {r["intent"]: r["cnt"] for r in intent_rows}

            tool_agg = self._conn.execute(
                """
                SELECT COUNT(*) AS total_tool_calls,
                       COALESCE(SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END), 0) AS tool_failures
                FROM tool_executions
                """
            ).fetchone()
            tool_rows = self._conn.execute(
                "SELECT tool_name, COUNT(*) AS cnt FROM tool_executions GROUP BY tool_name"
            ).fetchall()
            tool_counts = {r["tool_name"]: r["cnt"] for r in tool_rows}

            cust_counts = self._conn.execute(
                """
                SELECT COALESCE(SUM(CASE WHEN is_sample = 0 THEN 1 ELSE 0 END), 0) AS live_cnt,
                       COALESCE(SUM(CASE WHEN is_sample = 1 THEN 1 ELSE 0 END), 0) AS sample_cnt
                FROM customers
                """
            ).fetchone()

            return {
                "total_chats": int(agg["total_chats"] or 0),
                "active_sessions": self.active_session_count(),
                "total_tool_calls": int(tool_agg["total_tool_calls"] or 0),
                "tool_failures": int(tool_agg["tool_failures"] or 0),
                "escalations": int(agg["escalations"] or 0),
                "api_errors": int(agg["api_errors"] or 0),
                "intent_counts": intent_counts,
                "tool_counts": tool_counts,
                "total_input_tokens": int(agg["total_input_tokens"] or 0),
                "total_output_tokens": int(agg["total_output_tokens"] or 0),
                "catalog_size": len(self.list_products()),
                "orders_count": len(self.list_orders()),
                "tickets_count": len(self.list_tickets()),
                "customers_captured": int(cust_counts["live_cnt"] or 0),
                "sample_customers_count": int(cust_counts["sample_cnt"] or 0),
            }

    # ---- Prompt Evaluations ----
    def save_prompt_evaluation(self, report: dict[str, Any]) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO prompt_evaluations (
                    mode, provider, model, cases_evaluated, summary_json, report_json, executed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report.get("mode", "live_claude"),
                    report.get("provider", "anthropic"),
                    report.get("model", ""),
                    int(report.get("cases_evaluated", 0)),
                    json.dumps(report.get("summary", {})),
                    json.dumps(report),
                    report.get("executed_at", _utc_now_iso()),
                ),
            )
            self._conn.commit()

    def get_latest_prompt_evaluation(self) -> Optional[dict[str, Any]]:
        with self._lock:
            row = self._conn.execute(
                "SELECT report_json FROM prompt_evaluations ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            return json.loads(row["report_json"])

    def get_database_overview(self) -> dict[str, Any]:
        with self._lock:
            tables: dict[str, int] = {}
            for tbl in self._ALL_TABLES:
                row = self._conn.execute(f"SELECT COUNT(*) AS cnt FROM {tbl}").fetchone()
                tables[tbl] = int(row["cnt"] if row else 0)
            size_bytes = (
                self.db_path.stat().st_size
                if isinstance(self.db_path, Path) and self.db_path.exists()
                else 0
            )
            return {
                "engine": "SQLite 3 (WAL)",
                "database_file": str(self.db_path.name) if isinstance(self.db_path, Path) else ":memory:",
                "size_bytes": size_bytes,
                "tables": tables,
                "total_records": sum(tables.values()),
            }

    # ---- Owner Audit Trail & Monitoring ----
    def log_activity(
        self,
        user_email: str,
        user_name: str,
        user_role: str,
        action: str,
        details: str,
        session_id: Optional[str] = None,
        status: str = "ok",
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO activity_logs (
                    user_email, user_name, user_role, action, details, session_id, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user_email.strip().lower(),
                    user_name.strip(),
                    user_role.strip(),
                    action.strip(),
                    details.strip(),
                    session_id,
                    status,
                    _utc_now_iso(),
                ),
            )
            self._conn.commit()

    def get_owner_activity_report(self, limit: int = 60) -> dict[str, Any]:
        with self._lock:
            act_rows = self._conn.execute(
                "SELECT * FROM activity_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            activities = [
                {
                    "id": r["id"],
                    "user_email": r["user_email"],
                    "user_name": r["user_name"],
                    "user_role": r["user_role"],
                    "action": r["action"],
                    "details": r["details"],
                    "session_id": r["session_id"],
                    "status": r["status"],
                    "created_at": r["created_at"],
                }
                for r in act_rows
            ]

            chat_rows = self._conn.execute(
                """
                SELECT m.id, m.session_id, m.role, m.content, m.created_at,
                       s.user_email, s.last_intent
                FROM session_messages m
                LEFT JOIN sessions s ON s.session_id = m.session_id
                ORDER BY m.id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            recent_chats = [
                {
                    "id": r["id"],
                    "session_id": r["session_id"],
                    "user_email": r["user_email"] or "anonymous",
                    "role": r["role"],
                    "content": r["content"],
                    "intent": r["last_intent"] or "General support",
                    "created_at": r["created_at"],
                }
                for r in chat_rows
            ]

            tool_rows = self._conn.execute(
                "SELECT * FROM tool_executions ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            recent_tools = [
                {
                    "id": r["id"],
                    "session_id": r["session_id"],
                    "user_email": r["user_email"] or "anonymous",
                    "tool_name": r["tool_name"],
                    "arguments": json.loads(r["arguments_json"]),
                    "success": bool(r["success"]),
                    "duration_ms": r["duration_ms"],
                    "error": r["error"],
                    "created_at": r["created_at"],
                }
                for r in tool_rows
            ]

            user_rows = self._conn.execute(
                "SELECT user_id, full_name, email, role, is_demo, email_verified, created_at FROM users ORDER BY created_at DESC"
            ).fetchall()
            users = [
                {
                    "user_id": r["user_id"],
                    "full_name": r["full_name"],
                    "email": r["email"],
                    "role": r["role"],
                    "is_demo": bool(r["is_demo"]),
                    "email_verified": bool(r["email_verified"]),
                    "created_at": r["created_at"],
                }
                for r in user_rows
            ]

            return {
                "activities": activities,
                "recent_chats": recent_chats,
                "recent_tools": recent_tools,
                "users": users,
            }

    # ---- Authentication (Salted PBKDF2-SHA256 + Persistent Tokens & OTPs) ----
    @staticmethod
    def _hash_password(password: str, salt: str) -> str:
        digest = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            salt.encode("utf-8"),
            120_000,
        )
        return digest.hex()

    def _ensure_demo_user(self) -> None:
        with self._lock:
            demo_email = settings.demo_user_email.strip().lower()
            existing = self._conn.execute(
                "SELECT user_id, role FROM users WHERE email = ?", (demo_email,)
            ).fetchone()
            if existing:
                if existing["role"] != "user":
                    self._conn.execute(
                        "UPDATE users SET role = 'user' WHERE email = ?", (demo_email,)
                    )
                    self._conn.commit()
                return
            salt = secrets.token_hex(16)
            self._conn.execute(
                """
                INSERT INTO users (
                    user_id, full_name, email, role, is_demo, email_verified,
                    salt, password_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "USR-DEMO-01",
                    "Customer Demo User",
                    demo_email,
                    "user",
                    1,
                    1,
                    salt,
                    self._hash_password(settings.demo_user_password, salt),
                    _utc_now_iso(),
                ),
            )
            self._conn.commit()

    def _ensure_owner_user(self) -> None:
        with self._lock:
            owner_email = settings.owner_email.strip().lower()
            existing = self._conn.execute(
                "SELECT user_id, role FROM users WHERE email = ?", (owner_email,)
            ).fetchone()
            if existing:
                if existing["role"] != "owner":
                    self._conn.execute(
                        "UPDATE users SET role = 'owner', email_verified = 1 WHERE email = ?",
                        (owner_email,),
                    )
                    self._conn.commit()
                return
            salt = secrets.token_hex(16)
            self._conn.execute(
                """
                INSERT INTO users (
                    user_id, full_name, email, role, is_demo, email_verified,
                    salt, password_hash, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "USR-OWNER-01",
                    "Website Owner",
                    owner_email,
                    "owner",
                    0,
                    1,
                    salt,
                    self._hash_password(settings.owner_password, salt),
                    _utc_now_iso(),
                ),
            )
            self._conn.commit()

    @staticmethod
    def _public_user(user: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        return {
            "user_id": user["user_id"],
            "full_name": user["full_name"],
            "email": user["email"],
            "role": user["role"] if "role" in user.keys() else "user",
            "is_demo": bool(user["is_demo"]),
            "email_verified": bool(user["email_verified"]),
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
            if self._conn.execute("SELECT 1 FROM users WHERE email = ?", (cleaned_email,)).fetchone():
                raise ValueError("EMAIL_EXISTS")
            existing = self._conn.execute(
                "SELECT last_sent_at FROM pending_verifications WHERE email = ?", (cleaned_email,)
            ).fetchone()
            if existing and (now - existing["last_sent_at"]) < cooldown_seconds:
                wait_s = int(cooldown_seconds - (now - existing["last_sent_at"])) + 1
                raise ValueError(f"RESEND_COOLDOWN:{wait_s}")

            code = f"{secrets.randbelow(900000) + 100000}"
            pwd_salt = secrets.token_hex(16)
            code_salt = secrets.token_hex(16)
            self._conn.execute(
                """
                INSERT INTO pending_verifications (
                    email, full_name, salt, password_hash, code_salt, code_hash,
                    expires_at, last_sent_at, attempts
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0)
                ON CONFLICT(email) DO UPDATE SET
                    full_name = excluded.full_name,
                    salt = excluded.salt,
                    password_hash = excluded.password_hash,
                    code_salt = excluded.code_salt,
                    code_hash = excluded.code_hash,
                    expires_at = excluded.expires_at,
                    last_sent_at = excluded.last_sent_at,
                    attempts = 0
                """,
                (
                    cleaned_email,
                    full_name.strip(),
                    pwd_salt,
                    self._hash_password(password, pwd_salt),
                    code_salt,
                    self._hash_password(code, code_salt),
                    now + ttl_seconds,
                    now,
                ),
            )
            self._conn.commit()
            return code

    def clear_pending_verification(self, email: str) -> None:
        cleaned_email = email.strip().lower()
        with self._lock:
            self._conn.execute("DELETE FROM pending_verifications WHERE email = ?", (cleaned_email,))
            self._conn.commit()

    def verify_pending_code(self, email: str, code: str) -> dict[str, Any]:
        cleaned_email = email.strip().lower()
        cleaned_code = code.strip()
        now = time.time()
        with self._lock:
            if self._conn.execute("SELECT 1 FROM users WHERE email = ?", (cleaned_email,)).fetchone():
                self._conn.execute("DELETE FROM pending_verifications WHERE email = ?", (cleaned_email,))
                self._conn.commit()
                raise ValueError("EMAIL_EXISTS")
            pending = self._conn.execute(
                "SELECT * FROM pending_verifications WHERE email = ?", (cleaned_email,)
            ).fetchone()
            if not pending:
                raise ValueError("NO_PENDING_CODE")
            if now > pending["expires_at"]:
                self._conn.execute("DELETE FROM pending_verifications WHERE email = ?", (cleaned_email,))
                self._conn.commit()
                raise ValueError("CODE_EXPIRED")
            if pending["attempts"] >= 5:
                self._conn.execute("DELETE FROM pending_verifications WHERE email = ?", (cleaned_email,))
                self._conn.commit()
                raise ValueError("TOO_MANY_ATTEMPTS")

            actual_hash = self._hash_password(cleaned_code, pending["code_salt"])
            if not hmac.compare_digest(pending["code_hash"], actual_hash):
                new_attempts = pending["attempts"] + 1
                if new_attempts >= 5:
                    self._conn.execute("DELETE FROM pending_verifications WHERE email = ?", (cleaned_email,))
                    self._conn.commit()
                    raise ValueError("TOO_MANY_ATTEMPTS")
                self._conn.execute(
                    "UPDATE pending_verifications SET attempts = ? WHERE email = ?",
                    (new_attempts, cleaned_email),
                )
                self._conn.commit()
                raise ValueError("INVALID_CODE")

            cnt_row = self._conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
            next_num = (cnt_row["cnt"] if cnt_row else 0) + 1
            uid = f"USR-{next_num:04d}"
            while self._conn.execute("SELECT 1 FROM users WHERE user_id = ?", (uid,)).fetchone():
                next_num += 1
                uid = f"USR-{next_num:04d}"

            user_dict = {
                "user_id": uid,
                "full_name": pending["full_name"],
                "email": cleaned_email,
                "role": "user",
                "is_demo": False,
                "email_verified": True,
            }
            self._conn.execute(
                """
                INSERT INTO users (
                    user_id, full_name, email, role, is_demo, email_verified,
                    salt, password_hash, created_at
                ) VALUES (?, ?, ?, 'user', 0, 1, ?, ?, ?)
                """,
                (
                    uid,
                    pending["full_name"],
                    cleaned_email,
                    pending["salt"],
                    pending["password_hash"],
                    _utc_now_iso(),
                ),
            )
            self._conn.execute("DELETE FROM pending_verifications WHERE email = ?", (cleaned_email,))
            self._conn.commit()
            return user_dict

    def register_user(self, full_name: str, email: str, password: str) -> dict[str, Any]:
        cleaned_email = email.strip().lower()
        with self._lock:
            if self._conn.execute("SELECT 1 FROM users WHERE email = ?", (cleaned_email,)).fetchone():
                raise ValueError("EMAIL_EXISTS")
            cnt_row = self._conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
            next_num = (cnt_row["cnt"] if cnt_row else 0) + 1
            uid = f"USR-{next_num:04d}"
            salt = secrets.token_hex(16)
            self._conn.execute(
                """
                INSERT INTO users (
                    user_id, full_name, email, role, is_demo, email_verified,
                    salt, password_hash, created_at
                ) VALUES (?, ?, ?, 'user', 0, 1, ?, ?, ?)
                """,
                (
                    uid,
                    full_name.strip(),
                    cleaned_email,
                    salt,
                    self._hash_password(password, salt),
                    _utc_now_iso(),
                ),
            )
            self._conn.commit()
            return {
                "user_id": uid,
                "full_name": full_name.strip(),
                "email": cleaned_email,
                "role": "user",
                "is_demo": False,
                "email_verified": True,
            }

    def authenticate_user(self, email: str, password: str) -> Optional[dict[str, Any]]:
        cleaned_email = email.strip().lower()
        with self._lock:
            user = self._conn.execute(
                "SELECT * FROM users WHERE email = ?", (cleaned_email,)
            ).fetchone()
            if not user:
                return None
            actual_hash = self._hash_password(password, user["salt"])
            if not hmac.compare_digest(user["password_hash"], actual_hash):
                return None
            return self._public_user(user)

    def create_auth_token(self, user: dict[str, Any], ttl_seconds: int = 28800) -> tuple[str, int]:
        token = secrets.token_urlsafe(32)
        expires_at = time.time() + ttl_seconds
        with self._lock:
            self._conn.execute(
                "INSERT INTO auth_tokens (token, user_json, expires_at, created_at) VALUES (?, ?, ?, ?)",
                (token, json.dumps(dict(user)), expires_at, _utc_now_iso()),
            )
            self._conn.commit()
        return token, ttl_seconds

    def verify_auth_token(self, token: str) -> Optional[dict[str, Any]]:
        if not token:
            return None
        with self._lock:
            row = self._conn.execute(
                "SELECT user_json, expires_at FROM auth_tokens WHERE token = ?", (token,)
            ).fetchone()
            if not row:
                return None
            if time.time() > row["expires_at"]:
                self._conn.execute("DELETE FROM auth_tokens WHERE token = ?", (token,))
                self._conn.commit()
                return None
            return json.loads(row["user_json"])

    def revoke_auth_token(self, token: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM auth_tokens WHERE token = ?", (token,))
            self._conn.commit()
            return cur.rowcount > 0
