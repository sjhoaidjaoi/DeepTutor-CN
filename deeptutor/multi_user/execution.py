"""Server-bound authorization for delayed work. Never hold the identity lock across await."""
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from .campus import job_identity
from .models import CurrentUser


@dataclass(frozen=True)
class Execution:
    actor: CurrentUser
    partner_id: str = ""

    def check(self):
        actor = self.actor
        actor.check_session()
        if not actor.generation or job_identity(actor.id) != actor:
            raise PermissionError("Job owner changed")
        if self.partner_id:
            from .partner_access import require_scheduled_owner

            require_scheduled_owner(self.partner_id, actor.id)
        return actor


current_execution: ContextVar[Execution | None] = ContextVar("execution", default=None)


@contextmanager
def bind_execution(execution):
    execution.check()
    token = current_execution.set(execution)
    try:
        yield
    finally:
        current_execution.reset(token)


def checkpoint():
    execution = current_execution.get()
    if execution:
        execution.check()
    return execution


@contextmanager
def sensitive_io(owner: CurrentUser | None = None):
    """Serialize short synchronous storage operations with credential changes."""
    if owner is None and current_execution.get() is None:
        yield
        return
    from .identity import USERS_FILE
    from .store import locked

    # locked() translates OSError (including PermissionError) to auth storage
    # failure. Keep application exceptions distinct from lock acquisition errors.
    stack = ExitStack()
    stack.enter_context(locked(USERS_FILE.parent))
    try:
        checkpoint()
        if owner is not None:
            from .campus import active_user

            if active_user() != owner:
                raise PermissionError("Resource owner changed")
        yield
    finally:
        stack.close()


def authorized_turn(fn):
    """Bind before admission. Child tasks and asyncio.to_thread inherit the snapshot."""
    from functools import wraps

    @wraps(fn)
    async def wrapper(*args, **kwargs):
        from .campus import active_user, campus

        if not campus():
            return await fn(*args, **kwargs)
        actor = active_user()
        with bind_execution(current_execution.get() or Execution(actor)):
            return await fn(*args, **kwargs)

    return wrapper


def authorization_lost():
    try:
        checkpoint()
    except Exception:
        return True
    return False
