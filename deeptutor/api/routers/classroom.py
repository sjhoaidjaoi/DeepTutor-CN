"""Only the personal lecture launcher can connect to the single-owner engine."""
import os
import sqlite3
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from deeptutor.multi_user.context import get_current_user
from deeptutor.services.cn_study import classroom, training
from deeptutor.services.cn_study.store import RevisionConflict
from deeptutor.services.workspace.context import current_workspace_id

LOCAL = "http://127.0.0.1:19066"


class Command(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["practice", "list", "start", "refresh", "mistakes", "opened", "resume"]
    request: UUID | None = None
    stage: str = Field(default="", pattern="^[a-zA-Z0-9_-]{1,128}$")
    topic: str = Field(default="", max_length=180)
    book: str = Field(default="", pattern="^(?:[a-f0-9]{32})?$")
    page: int = Field(default=0, ge=0, le=100000, strict=True)


def create_router(resolve):
    router = APIRouter()

    @router.post("/cn/v1/courses/{course_id}/classroom")
    def handle(course_id: str, payload: Command, request: Request, response: Response):
        store = resolve(response)
        if (os.getenv("DEEPTUTOR_CN_CLASSROOM") != "1" or current_workspace_id()
                or get_current_user().id != "local-admin" or request.headers.get("origin") != LOCAL):
            raise HTTPException(403, "LOCAL_ONLY")
        key = str(payload.request)
        count = 0
        try:
            if payload.action == "resume":
                return {"last": classroom.resume(store, course_id)}
            if payload.action != "list" and not payload.request:
                raise ValueError
            if payload.action == "opened":
                return {"opened_ms": classroom.opened(store, course_id, key, payload.stage)}
            if payload.action == "start":
                if not classroom.model_enabled():
                    raise HTTPException(503, "MODEL_DISABLED")
                if not payload.topic or bool(payload.book) != bool(payload.page):
                    raise ValueError
                classroom.start(store, course_id, key, payload.topic, payload.book, payload.page)
            elif payload.action == "practice":
                if not payload.book or not payload.page:
                    raise ValueError
                classroom.practice(store, course_id, key, payload.book, payload.page)
            elif payload.action == "refresh":
                classroom.refresh(store, course_id, key)
            elif payload.action == "mistakes":
                count = classroom.mistakes(store, course_id, key)
            result = {"jobs": classroom.history(store, course_id), "added": count}
            if payload.action == "list":
                result["engine"] = classroom.availability()
            return result
        except training.SourceUnavailable as exc:
            raise HTTPException(410, "SOURCE_UNAVAILABLE") from exc
        except RevisionConflict as exc:
            raise HTTPException(409, "STUDY_BUSY") from exc
        except classroom.Unavailable as exc:
            raise HTTPException(502, "CLASSROOM_UNAVAILABLE") from exc
        except LookupError as exc:
            raise HTTPException(404, "NOT_FOUND") from exc
        except ValueError as exc:
            raise HTTPException(422, "INVALID_INPUT") from exc
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(503, "STUDY_UNAVAILABLE") from exc

    return router
