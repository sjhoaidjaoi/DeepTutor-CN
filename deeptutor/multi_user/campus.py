"""Campus policy, shared by startup, preflight and background work."""
from contextlib import contextmanager
import os
from urllib.parse import urlsplit


def campus():
    return os.getenv("DEEPTUTOR_CAMPUS", "").lower() not in ("", "0", "false")


# Pending individual campus acceptance. Preserve personal capability dispatch.
RESTRICTED_TURNS = frozenset({
    "deep_solve", "immersive_reading", "mastery_path", "deep_research",
    "deep_question", "math_animator", "video_lesson", "visualize", "audio_overview",
})


def require_turn(name: str) -> None:
    if campus() and name in RESTRICTED_TURNS:
        raise PermissionError(f"Capability '{name}' is disabled in campus mode.")


def origin():
    value = os.getenv("CAMPUS_ORIGIN", "")
    parsed = urlsplit(value)
    if (not parsed.hostname or parsed.username or "*" in value
            or value != "https://" + parsed.netloc):
        raise RuntimeError("Campus requires one explicit HTTPS origin")
    return value


def active_user():
    from .context import get_current_user_or_none
    from .identity import load_users
    from .revocation import is_revoked

    from .execution import checkpoint

    execution = checkpoint()
    user = get_current_user_or_none()
    if execution:
        if user == execution.actor:
            return user
        if execution.partner_id:
            from deeptutor.core.identities import partner_user_id

            if user and user.id == partner_user_id(execution.partner_id) and not user.is_admin:
                return execution.actor
        raise PermissionError("Execution identity changed")
    if user:
        user.check_session()
    record = load_users().get(user.username) if user else None
    if (not record or record["disabled"] or record["id"] != user.id
            or (user.generation is not None and user.generation != record["generation"])
            or record["role"] != user.role or is_revoked(user.username, user.id)):
        raise PermissionError("Inactive campus identity")
    return user


def job_identity(uid: str):
    """Reconstruct a persisted campus owner only from the live local account."""
    from .identity import get_user_by_id
    from .models import CurrentUser
    from .paths import scope_for_user
    from .revocation import is_revoked

    found = get_user_by_id(uid)
    if not found or found[1]["disabled"] or is_revoked(found[0], uid):
        raise PermissionError("Inactive job owner")
    name, record = found
    return CurrentUser(uid, name, record["role"],
                       scope_for_user(uid, is_admin=record["role"] == "admin"),
                       generation=record["generation"])


def monitor_execution():
    """Cancel a running campus job on revocation. Caller cancels watcher on exit."""
    import asyncio

    if not campus():
        return None
    owner = active_user()
    task = asyncio.current_task()

    async def poll():
        while True:
            await asyncio.sleep(1)
            try:
                if await asyncio.to_thread(active_user) == owner:
                    continue
            except Exception:
                pass  # Storage unavailable is also a loss of authorization.
            task.cancel()
            return

    return asyncio.create_task(poll())


@contextmanager
def guarded_execution():
    from contextlib import nullcontext
    from .execution import Execution, bind_execution, current_execution

    scope = nullcontext()
    if campus() and current_execution.get() is None:
        scope = bind_execution(Execution(active_user()))
    with scope:
        watcher = monitor_execution()
        try:
            yield
        finally:
            if watcher:
                watcher.cancel()


def validate():
    from deeptutor.services import auth
    from deeptutor.services.config import load_auth_settings, load_model_budget_settings
    from .identity import load_users
    from .revocation import is_revoked, revoked_file

    from deeptutor.services.config import load_system_settings
    from .identity import SECRET_FILE

    import httpx

    origin()
    try:
        # Validate proxy and NO_PROXY syntax without making a request.
        with httpx.Client():
            pass
    except (httpx.InvalidURL, ValueError):
        raise RuntimeError("Invalid campus proxy configuration") from None
    system = load_system_settings()
    if (system["backend_port"], system["frontend_port"]) != (8001, 3782):
        raise RuntimeError("Campus requires fixed service ports")
    if not SECRET_FILE.is_file() or SECRET_FILE.read_text().strip() != auth.AUTH_SECRET:
        raise RuntimeError("Campus requires persistent signing material")
    settings = load_auth_settings()
    if (not auth.AUTH_ENABLED or not settings["enabled"] or auth.POCKETBASE_ENABLED
            or auth.AUTH_PASSWORD_HASH or not settings["cookie_secure"]
            or not 0 < auth.TOKEN_EXPIRE_HOURS <= 24 or len(auth.AUTH_SECRET) < 32):
        raise RuntimeError("Campus requires secure built-in authentication")
    if not revoked_file().is_file():
        raise RuntimeError("Initialize revocation storage before campus startup")
    from .revocation import verify_authority
    from .store import locked

    with locked(SECRET_FILE.parent):
        if (SECRET_FILE.parent / "restore.pending").exists():
            raise RuntimeError("Incomplete recovery requires offline reconciliation")
        from .session_revocation import read_sessions

        verify_authority(SECRET_FILE.parent)
        read_sessions(SECRET_FILE.parent / "revoked_sessions.json")
        users = load_users()
    admins = [row for name, row in users.items() if row["role"] == "admin"
              and not row["disabled"] and not is_revoked(name, row["id"])]
    if not admins or any(not row["hash"].startswith(("$2b$", "$2a$"))
                         or len(row["hash"]) != 60 or any(
                         auth.verify_password(weak, row["hash"])
                         for weak in ("admin", "password", "12345678", "admin123"))
                         for row in admins):
        raise RuntimeError("Provision a secure campus administrator")
    budget = load_model_budget_settings()
    if (not budget["enabled"] or budget["precision"] != "exact_network"
            or budget["global_max_calls"] is None):
        raise RuntimeError("Campus requires network budgets")
