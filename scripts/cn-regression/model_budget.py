"""Request-level budget for a test transport, shared across workers by SQLite."""

from contextlib import closing
from pathlib import Path
import sqlite3

import httpx


KINDS = ("llm", "embedding", "rerank", "other")


class BudgetDenied(RuntimeError):
    pass


class RequestBudget:
    def __init__(self, path: Path, *, enabled: bool = False, limits: dict[str, int] | None = None):
        limits = limits or {}
        if set(limits) - set(KINDS) or any(type(value) is not int or value < 0 for value in limits.values()):
            raise ValueError("Budget limits must be nonnegative integers for supported request kinds")
        self.path = path
        expected = [(kind, int(enabled), limits.get(kind, 0)) for kind in sorted(KINDS)]
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("CREATE TABLE IF NOT EXISTS policy (kind TEXT PRIMARY KEY, enabled INT, cap INT)")
            conn.execute("""CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY, at TEXT DEFAULT CURRENT_TIMESTAMP,
                kind TEXT, session_id TEXT, source TEXT, result TEXT)""")
            conn.executemany("INSERT OR IGNORE INTO policy VALUES (?, ?, ?)", expected)
            if conn.execute("SELECT * FROM policy ORDER BY kind").fetchall() != expected:
                raise ValueError("All workers must use one immutable budget policy per regression run")

    def connect(self):
        return sqlite3.connect(self.path, timeout=15)

    def reserve(self, kind: str, *, session_id: str | None, source: str) -> None:
        if kind not in KINDS:
            raise BudgetDenied("Unknown model request category")
        if source not in {"foreground", "background", "retry"}:
            raise ValueError("Unknown model request source")
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            enabled, cap = conn.execute("SELECT enabled, cap FROM policy WHERE kind = ?", (kind,)).fetchone()
            used = conn.execute("SELECT COUNT(*) FROM attempts WHERE kind = ? AND result = 'reserved'", (kind,)).fetchone()[0]
            result = "disabled" if not enabled else "exhausted" if used >= cap else "reserved"
            conn.execute("INSERT INTO attempts (kind, session_id, source, result) VALUES (?, ?, ?, ?)",
                         (kind, session_id, source, result))
        if result != "reserved":
            raise BudgetDenied(f"{kind} request {result}")

    def records(self) -> list[dict]:
        with closing(self.connect()) as conn:
            conn.row_factory = sqlite3.Row
            return [dict(row) for row in conn.execute("SELECT * FROM attempts ORDER BY id")]


class BudgetedModelTransport(httpx.BaseTransport, httpx.AsyncBaseTransport):
    """Apply the gate immediately before each send to an in-memory fake service."""

    def __init__(self, budget: RequestBudget, fake_service: httpx.MockTransport, *, credential: str):
        if not isinstance(fake_service, httpx.MockTransport) or not credential.startswith("fixture-"):
            raise ValueError("Phase 01-R1 accepts only an in-memory service and a fixture credential")
        self.budget = budget
        self.service = fake_service
        self.credential = credential

    def authorize(self, request: httpx.Request) -> None:
        url = request.url
        if (url.scheme, url.host, url.port, request.method) != ("http", "phase01-r1-model.invalid", None, "POST"):
            raise BudgetDenied("Model request did not target the isolated fixture")
        kind = {
            "/v1/chat/completions": "llm", "/v1/embeddings": "embedding",
            "/v1/rerank": "rerank", "/v1/other": "other",
        }.get(url.path)
        if kind is None:
            raise BudgetDenied("Model request did not match a fixture route")
        self.budget.reserve(kind, session_id=request.extensions.get("test_session_id"),
                            source=request.extensions.get("test_source", "foreground"))
        request.headers["authorization"] = f"Bearer {self.credential}"

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        self.authorize(request)
        return self.service.handle_request(request)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.authorize(request)
        return await self.service.handle_async_request(request)
