"""Live multi-user isolation probe for the campus beta.

Runs against a *running* backend that has auth enabled (see
``deploy/campus/README.zh-CN.md`` for the isolated-home recipe). It exercises
the real HTTP surface with three accounts — admin, student A, student B — and
records the status code of every negative-authorization attempt as evidence.

Usage:
    python scripts/campus_isolation_probe.py --base http://127.0.0.1:8002 \
        --admin admin --admin-password '...' --out docs/agent/evidence/beta02/multi_user_live.json

Exit code is 0 only when every expectation holds.
"""

from __future__ import annotations

import argparse
import os
import json
import secrets
import string
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests


def _password() -> str:
    alphabet = string.ascii_letters + string.digits
    return "Cb-" + "".join(secrets.choice(alphabet) for _ in range(14))


def _record(results: list[dict], name: str, ok: bool, detail) -> None:
    results.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {detail}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default="http://127.0.0.1:8002")
    parser.add_argument("--admin", default="admin")
    parser.add_argument("--admin-password", default=os.environ.get("PROBE_PASSWORD"))
    parser.add_argument("--local-fixtures", action="store_true")
    parser.add_argument("--out", default="docs/agent/evidence/beta02/multi_user_live.json")
    args = parser.parse_args()

    base = args.base.rstrip("/")
    if not args.admin_password:
        parser.error("Set PROBE_PASSWORD")
    if args.local_fixtures and not (base.startswith("http://127.0.0.1:") and
            os.getenv("DEEPTUTOR_MODEL_RUNTIME_MODE") == "offline_test" and os.getenv("DEEPTUTOR_HOME")):
        parser.error("Fixtures require an isolated local offline home")
    results: list[dict] = []
    suffix = secrets.token_hex(3)
    user_a, user_b = f"stu_a_{suffix}", f"stu_b_{suffix}"
    pass_a, pass_b = _password(), _password()

    anon = requests.Session()
    admin = requests.Session()
    client_a = requests.Session()
    client_b = requests.Session()

    try:
        status = anon.get(f"{base}/api/auth/status", timeout=30).json()
        _record(results, "auth_enabled", status.get("enabled") is True, status)

        r = anon.get(f"{base}/api/notebooks", timeout=30)
        _record(results, "anon_notebooks_denied", r.status_code in (401, 403), r.status_code)

        r = admin.post(
            f"{base}/api/auth/login",
            json={"username": args.admin, "password": args.admin_password},
            timeout=30,
        )
        role = r.json().get("role") if r.status_code == 200 else None
        _record(results, "admin_login", r.status_code == 200 and role == "admin",
                {"status": r.status_code, "role": role})

        for name, pwd in ((user_a, pass_a), (user_b, pass_b)):
            r = admin.post(f"{base}/api/auth/users", json={"username": name, "password": pwd}, timeout=30)
            _record(results, f"create_{name}", r.status_code == 201, r.status_code)

        for client, name, pwd in ((client_a, user_a, pass_a), (client_b, user_b, pass_b)):
            r = client.post(f"{base}/api/auth/login", json={"username": name, "password": pwd}, timeout=30)
            _record(results, f"login_{name}", r.status_code == 200, r.status_code)

        r = client_a.post(f"{base}/api/notebooks", json={"name": f"probe-nb-{suffix}"}, timeout=30)
        notebook_id = None
        if r.status_code in (200, 201):
            body = r.json()
            notebook_id = body.get("id") or body.get("notebook", {}).get("id")
        _record(results, "student_a_create_notebook", bool(notebook_id),
                {"status": r.status_code, "id": notebook_id})

        if notebook_id:
            r = client_a.get(f"{base}/api/notebooks/{notebook_id}", timeout=30)
            _record(results, "student_a_reads_own_notebook", r.status_code == 200, r.status_code)

            r = client_b.get(f"{base}/api/notebooks/{notebook_id}", timeout=30)
            _record(results, "student_b_blocked_on_other_notebook", r.status_code in (403, 404), r.status_code)

            r = client_b.get(f"{base}/api/notebooks", timeout=30)
            listed = {item["id"] for item in r.json()["notebooks"]}
            _record(results, "student_b_list_excludes_other_notebook", r.status_code == 200 and notebook_id not in listed and suffix not in r.text,
                    {"status": r.status_code, "count": len(listed)})

            r = anon.get(f"{base}/api/notebooks/{notebook_id}", timeout=30)
            _record(results, "anon_blocked_on_notebook", r.status_code in (401, 403), r.status_code)

        r = client_b.post(f"{base}/api/auth/users", json={"username": f"escalation_{suffix}", "password": _password()}, timeout=30)
        _record(results, "student_cannot_create_users", r.status_code == 403, r.status_code)

        marker = "private-" + secrets.token_hex(6)

        def check(client, method, path, expected, *, contains=False, **kwargs):
            response = client.request(method, base + path, timeout=30, **kwargs)
            present = marker in response.text
            _record(results, method + " " + path, response.status_code in expected and present == contains,
                    dict(expected=expected, status=response.status_code, marker_present=present,
                         expected_marker=contains, actor="A" if client is client_a else "B" if client is client_b else "admin"))
            return response

        denied = [403, 404]
        check(client_a, "GET", "/api/auth/users", [403])
        if args.local_fixtures:
            import asyncio
            from deeptutor.multi_user.identity import load_users
            from deeptutor.multi_user.paths import user_context
            from deeptutor.multi_user.context import user_from_token_payload
            from deeptutor.services.auth import TokenPayload
            from deeptutor.services.session import get_session_store

            for owner, client in [(user_a, client_a), (user_b, client_b)]:
                uid = load_users()[owner]["id"]
                with user_context(user_from_token_payload(TokenPayload(owner, "user", uid))):
                    session = asyncio.run(get_session_store().create_session(title=marker))
                path = "/api/sessions/" + session["id"]
                check(client, "GET", path, [200], contains=True)
            check(client_a, "GET", path, denied)
            check(client_a, "PATCH", path, denied, json={"title": "changed"})
            check(client_a, "DELETE", path, denied)
            check(client_b, "GET", path, [200], contains=True)

        nb = check(client_b, "POST", "/api/notebooks", [200, 201], json={"name": "draft"})
        path = "/api/notebooks/" + (nb.json().get("id") or nb.json()["notebook"]["id"])
        check(client_b, "PUT", path, [200], json={"name": marker}, contains=True)
        check(client_a, "GET", path, denied)
        check(client_a, "DELETE", path, denied)
        check(client_b, "GET", path, [200], contains=True)
        check(client_b, "DELETE", path, [200, 204])
        check(client_b, "GET", path, [404])
        event = check(client_b, "POST", "/api/calendar/events", [201], json={
            "title": marker, "start": "2026-12-17T01:00:00Z", "end": "2026-12-17T02:00:00Z",
        }, contains=True)
        path = "/api/calendar/events/" + event.json()["event"]["id"]
        check(client_a, "PATCH", path, denied, json={"changes": {"title": "changed"}})
        check(client_a, "DELETE", path, denied)
        check(client_a, "GET", "/api/calendar/export.ics", [200])
        check(client_b, "GET", "/api/calendar/export.ics", [200], contains=True)
        check(client_b, "PATCH", path, [200], json={"changes": {"title": "changed"}})
        check(client_b, "DELETE", path, [200, 204])
        board = check(client_b, "POST", "/api/task-board/cards", [201],
                      json={"title": marker}, contains=True)
        path = "/api/task-board/cards/" + board.json()["cards"][0]["id"]
        check(client_a, "GET", "/api/task-board", [200])
        check(client_a, "PATCH", path, denied, json={"title": "changed"})
        check(client_b, "GET", "/api/task-board", [200], contains=True)
        check(client_b, "PATCH", path, [200], json={"archived": True}, contains=True)
        kb = "probe" + suffix
        check(client_b, "POST", "/api/knowledge-bases", [200, 201], data={"name": kb})
        path = "/api/knowledge-bases/" + kb
        check(client_b, "GET", path, [200])
        check(client_a, "GET", path, denied)
        check(client_a, "POST", path + "/upload", denied, files={"files": ("fixture.txt", b"test")})
        check(client_a, "DELETE", path, denied)
        check(client_b, "GET", path, [200])

        r = client_a.post(f"{base}/api/auth/logout", timeout=30)
        _record(results, "student_a_logout", r.status_code == 200, r.status_code)
        r = client_a.get(f"{base}/api/notebooks", timeout=30)
        _record(results, "student_a_after_logout_denied", r.status_code in (401, 403), r.status_code)

        r = admin.delete(f"{base}/api/auth/users/{user_b}", timeout=30)
        _record(results, "admin_deletes_student_b", r.status_code == 200, r.status_code)
        r = client_b.get(f"{base}/api/notebooks", timeout=30)
        _record(results, "deleted_user_denied", r.status_code in (401, 403), r.status_code)
        check(admin, "POST", "/api/auth/users", [201], json={"username": user_b, "password": _password()})
        check(client_b, "GET", "/api/notebooks", [401, 403])
    finally:
        # Best-effort cleanup of the probe accounts.
        try:
            cleanup = requests.Session()
            cleanup.post(f"{base}/api/auth/login",
                         json={"username": args.admin, "password": args.admin_password}, timeout=30)
            for name in (user_a, user_b, f"escalation_{suffix}"):
                cleanup.delete(f"{base}/api/auth/users/{name}", timeout=30)
        except Exception as exc:  # noqa: BLE001 - cleanup must never hide results
            print(f"cleanup warning: {exc}", file=sys.stderr)

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "base_url": base,
        "accounts": {"admin": args.admin, "student_a": user_a, "student_b": user_b},
        "results": results,
        "passed": sum(1 for item in results if item["ok"]),
        "failed": sum(1 for item in results if not item["ok"]),
    }
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n{payload['passed']} passed, {payload['failed']} failed -> {out}")
    return 0 if payload["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
