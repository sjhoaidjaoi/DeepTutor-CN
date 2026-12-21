"""Member-only extensions of the CN student desk."""

from collections.abc import Callable
from contextlib import contextmanager
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from deeptutor.multi_user.context import get_current_user
from deeptutor.services import auth
from deeptutor.services.cn_study.community import Action, Community, CommunityError, local_origin
from deeptutor.runtime.home import get_runtime_data_root


@contextmanager
def member_session(request: Request, store, write=False):
    origin = local_origin()
    if not origin or not auth.AUTH_ENABLED or auth.POCKETBASE_ENABLED:
        raise HTTPException(404)
    user = get_current_user()
    if not user.session_id or user.id == "local-admin":
        raise HTTPException(401)
    if write and request.headers.get("origin") != origin:
        raise HTTPException(403)
    # get_path_service() resolves to the current member's private workspace.
    # Only the public snapshot store is installation-wide, outside all user roots.
    shared = get_runtime_data_root() / "system"
    if shared.is_symlink() or shared.resolve().parent != get_runtime_data_root().resolve():
        raise HTTPException(503)
    community = Community(shared, store.account, user.role == "admin")
    try:
        with community.transaction(write) as session:
            yield session
    except CommunityError as exc:
        raise HTTPException(exc.status) from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409) from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503) from exc


def create_router(scoped: Callable):
    router = APIRouter()
    store = Depends(scoped)

    @router.get("/community")
    def community_read(
        request: Request, view: str = Query("all", max_length=20),
        target: str = Query("", max_length=32), kind: str = Query("", max_length=12),
        q: str = Query("", max_length=80), page: int = Query(0, ge=0, le=100000), db=store,
    ):
        with member_session(request, db) as session:
            return session.read(view, target, kind, q, page)

    @router.post("/community")
    def community_action(request: Request, action: Action, db=store):
        with member_session(request, db, write=True) as session:
            return session.write(action)

    return router
