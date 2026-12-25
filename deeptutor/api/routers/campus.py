"""One short-lived timetable browser for the local desktop launcher."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import threading
import time

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from deeptutor.multi_user.context import get_current_user

_web = Path(__file__).resolve().parents[3] / "web"
_lock = threading.Lock()
_session = {}


class CampusAction(BaseModel):
    domain: str = Field(default="", max_length=80)
    token: str = Field(default="", max_length=80)
    cancel: bool = False


def _read(child):
    try:
        raw = child.stdout.readline(300000)
        rows = json.loads(raw) if raw else None
    except (OSError, ValueError):
        rows = None
    with _lock:
        if _session.get("child") is child:
            _session["result"] = rows
    try:
        child.wait(timeout=8)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()
    child.stdout.close()


def _clear():
    child = _session.get("child")
    if child:
        child.stdin.close()
    _session.clear()


def _expire(child):
    with _lock:
        if _session.get("child") is child:
            _clear()


def register(router, store):
    @router.post("/campus")
    def campus(action: CampusAction, request: Request, db=store):
        origin = os.environ.get("DEEPTUTOR_LOCAL_CAMPUS")
        if (not origin or get_current_user().id != "local-admin"
                or request.headers.get("origin") != origin):
            raise HTTPException(403)
        with _lock:
            if _session and time.monotonic() - _session["last"] > 25:
                _clear()
            if action.domain:
                allowed = json.loads((_web / "components/student/schools.json").read_text(encoding="utf8"))
                if not any(row["domain"] == action.domain for row in allowed):
                    raise HTTPException(422)
                if _session:
                    raise HTTPException(409)
                env = {k: v for k, v in os.environ.items() if k.upper() in {
                    "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PATH", "PATHEXT",
                    "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "LOCALAPPDATA",
                    "USERPROFILE", "APPDATA", "SYSTEMDRIVE"}}
                child = subprocess.Popen(
                    ["node", "scripts/campus.cjs", action.domain], cwd=_web, env=env,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                token = secrets.token_urlsafe(24)
                _session.update(token=token, identity=db.identity, child=child, last=time.monotonic())
                threading.Thread(target=_read, args=(child,), daemon=True).start()
                timer = threading.Timer(330, _expire, args=(child,))
                timer.daemon = True
                timer.start()
                return {"token": token}
            if not action.token or action.token != _session.get("token") or db.identity != _session.get("identity"):
                raise HTTPException(404)
            _session["last"] = time.monotonic()
            if action.cancel or "result" in _session:
                rows = None if action.cancel else _session.get("result")
                _clear()
                return {"finished": True, "rows": rows}
            return {"finished": False}
