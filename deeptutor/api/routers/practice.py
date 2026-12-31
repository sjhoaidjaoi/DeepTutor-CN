"""Practice workflow. Every operation resolves the current user's scoped store."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from fastapi.responses import StreamingResponse
import os
import sqlite3
import time
from typing import Annotated, Literal
from uuid import UUID
import zipfile

from defusedxml.ElementTree import ParseError
from fastapi import APIRouter, File, Form, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from deeptutor.multi_user.campus import campus
from deeptutor.multi_user.context import get_current_user
from deeptutor.services.cn_study.store import DoubtStore, RevisionConflict
from deeptutor.services.path_service import get_path_service
from deeptutor.services.practice.answers import check_answer
from deeptutor.services.practice.importing import MAX_BYTES, normalize_question, preview
from deeptutor.services.practice.scheduler import Rating, day_bounds
from deeptutor.services.practice.storage import PracticeStore, ReviewConflict
from deeptutor.services.session import get_sqlite_session_store
from deeptutor.services.workspace.context import current_workspace_id

from .question_notebook import NotebookEntryItem
from .classroom import create_router as classroom_router
from .student import create_router as student_router

router = APIRouter()


class NewDoubt(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    request_id: UUID
    course: str = Field(min_length=1, max_length=80)
    term: str = Field(default="", max_length=40)
    source: str = Field(default="", max_length=160)
    question: str = Field(min_length=1, max_length=1200)


class ChangeDoubt(BaseModel):
    model_config = ConfigDict(extra="forbid")
    request_id: UUID
    base_revision: int = Field(ge=1, strict=True)
    action: Literal["resolve", "reopen", "delete"]


def _doubts(response: Response) -> DoubtStore:
    response.headers["Cache-Control"] = "private, no-store"
    if campus() or os.getenv("DEEPTUTOR_CN_STUDY") != "1":
        raise HTTPException(404)
    user = get_current_user()
    try:
        user.check_session()
    except PermissionError as exc:
        raise HTTPException(401) from exc
    return DoubtStore(
        get_path_service().get_user_root(), user.id, user.generation, current_workspace_id()
    )


router.include_router(student_router(_doubts))
router.include_router(classroom_router(_doubts))


@router.get("/cn/v1/desk")
def course_desk(response: Response):
    """Only advertise the local panel where the current session has access."""
    response.headers["Cache-Control"] = "private, no-store"
    if campus() or os.getenv("DEEPTUTOR_CN_STUDY") != "1":
        return {"enabled": False}
    _doubts(response)
    return {"enabled": True}


@router.get("/cn/v1/doubts")
def list_doubts(response: Response):
    store = _doubts(response)
    try:
        rows = store.list_all()
        if any(row.get("links") for row in rows):
            _filter_materials(rows)
        return rows
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "STUDY_UNAVAILABLE") from exc


def _save_doubt(store: DoubtStore, payload: NewDoubt | ChangeDoubt, record_id=None):
    try:
        return {"id": store.save(
            str(payload.request_id), payload.model_dump(exclude={"request_id"}), record_id
        )}
    except RevisionConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404) from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "STUDY_UNAVAILABLE") from exc


@router.post("/cn/v1/doubts")
def create_doubt(payload: NewDoubt, response: Response):
    return _save_doubt(_doubts(response), payload)


@router.post("/cn/v1/doubts/{record_id}")
def change_doubt(record_id: str, payload: ChangeDoubt, response: Response):
    return _save_doubt(_doubts(response), payload, record_id)


class PageSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kb: str = Field(min_length=1, max_length=512)
    filename: str = Field(min_length=1, max_length=1024)
    page: int = Field(ge=1, le=100000, strict=True)
    digest: str = Field(default="", pattern=r"^[0-9a-f]{64}$")


class CourseChange(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["create", "rename", "archive", "restore", "link", "unlink", "annotate", "import_doubts"]
    question: str = Field(default="", max_length=1200)
    course: str = Field(default="", max_length=80)
    term: str = Field(default="", max_length=40)
    id: str = Field(default="", max_length=32)
    base_revision: int = Field(default=0, ge=0, strict=True)
    selection: PageSelection | None = None
    doubt_id: str = Field(default="", max_length=32)
    link_id: str = Field(default="", max_length=32)


def _filter_materials(rows):
    from deeptutor.services.cn_study import sources
    libraries = sources.libraries()
    for row in rows:
        row["links"] = [
            link if link["kb"] in libraries else {"id": link["id"], "unavailable": True}
            for link in row.get("links", [])
        ]
    return libraries


@router.get("/cn/v1/courses")
def list_courses(response: Response):
    store = _doubts(response)
    try:
        from deeptutor.services.cn_study import lesson_agents, photo_qa
        courses = store.catalog()
        for course in courses:
            course.update(streaming=True,grading_available=bool(getattr(lesson_agents.provider,"assessment",False)))
            if photo_qa.provider is not None and get_current_user().id == "local-admin":
                course["photo_available"] = True
        from deeptutor.services.cn_study import team_ai
        if callable(getattr(team_ai.provider, "generate", None)):
            for course in courses:
                course["team_stream_available"] = True
        if getattr(team_ai.provider, "personal", False) and get_current_user().id == "local-admin":
            for course in courses:
                course["team_model_available"] = True
        if getattr(lesson_agents.provider,"personal",False):
            for course in courses:
                course["cloud_available"] = True
                if (get_current_user().id == "local-admin"
                        and callable(getattr(lesson_agents.provider, "chat_reply", None))):
                    course["dialog_model"] = lesson_agents.provider.chat_model
                    course["dialog_models"] = getattr(lesson_agents.provider, "dialog_models", {})
        libraries = _filter_materials(courses)
        return {"courses": courses, "libraries": libraries}
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "STUDY_UNAVAILABLE") from exc


@router.get("/cn/v1/courses/{course_id}/progress")
def course_progress(course_id: str, response: Response):
    from deeptutor.services.cn_study.training import progress

    store = _doubts(response)
    try:
        return progress(store, course_id)
    except LookupError as exc:
        raise HTTPException(404) from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "STUDY_UNAVAILABLE") from exc


@router.get("/cn/v1/documents")
def course_files(response: Response, kb: str = Query(min_length=1, max_length=512)):
    from deeptutor.services.cn_study import sources

    _doubts(response)
    try:
        return sources.documents(kb)
    except (LookupError, ValueError, OSError) as exc:
        raise HTTPException(404, "MATERIAL_UNAVAILABLE") from exc


def _inspect_page(payload: PageSelection):
    from deeptutor.services.cn_study import sources

    try:
        return sources.inspect(payload.kb, payload.filename, payload.page, payload.digest)
    except (LookupError, ValueError, OSError) as exc:
        raise HTTPException(422, "MATERIAL_UNAVAILABLE") from exc


@router.post("/cn/v1/page")
def course_page(payload: PageSelection, response: Response):
    _doubts(response)
    return _inspect_page(payload)


@router.post("/cn/v1/courses")
def update_course(payload: CourseChange, response: Response):
    store = _doubts(response)
    if payload.action in ("create", "rename") and not payload.course:
        raise HTTPException(422, "COURSE_REQUIRED")
    values = payload.model_dump()
    if payload.action == "annotate" and (not payload.question or payload.doubt_id):
        raise HTTPException(422, "NEW_QUESTION_REQUIRED")
    if payload.action in ("link", "annotate"):
        if not payload.selection or not payload.selection.digest:
            raise HTTPException(422, "PREVIEW_REQUIRED")
        _inspect_page(payload.selection)
        values.update(payload.selection.model_dump())
    try:
        return {"id": store.course_change(payload.id, payload.base_revision, payload.action, values)}
    except (RevisionConflict, sqlite3.IntegrityError) as exc:
        raise HTTPException(409, "COURSE_CONFLICT") from exc
    except LookupError as exc:
        raise HTTPException(404) from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "STUDY_UNAVAILABLE") from exc


class StudyCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["plan", "save", "resume", "start", "hint", "submit", "report", "skip",
                    "explain", "appeal", "cancel_appeal", "withdraw",
                    "begin", "pause", "continue", "omit"]
    plan_revision: str = Field(default="", max_length=32)
    new_round: bool = Field(default=False, strict=True)
    base_revision: int | None = Field(default=None, ge=0, strict=True)
    reason: Literal["", "grading", "ambiguous", "other"] = ""
    request_id: UUID
    condition: str = Field(default="", max_length=32)
    goal: Literal["", "binary", "stack", "calculus", "linear", "physics"] = ""
    citation_id: str = Field(default="", max_length=32)
    attempt_id: str = Field(default="", max_length=32)
    answer: str = Field(default="", max_length=80)
    minutes: int = Field(default=15, ge=1, le=180, strict=True)
    focus: list[str] = Field(default_factory=list, max_length=15)
    exclude: list[str] = Field(default_factory=list, max_length=15)
    locked: list[str] = Field(default_factory=list, max_length=15)
    deadline_ms: int | None = Field(default=None, ge=0, le=8640000000000000)
    preview_id: str = Field(default="", max_length=64)


@router.post("/cn/v1/courses/{course_id}/training")
def train(course_id: str, payload: StudyCommand, response: Response):
    from deeptutor.services.cn_study.training import SourceUnavailable, run

    store = _doubts(response)
    try:
        return run(store, course_id, payload.model_dump(mode="json"))
    except SourceUnavailable as exc:
        raise HTTPException(410, "SOURCE_UNAVAILABLE") from exc
    except LookupError as exc:
        raise HTTPException(404) from exc
    except RevisionConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, "INVALID_COMMAND") from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "STUDY_UNAVAILABLE") from exc


class LectureFile(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field(pattern="^[a-f0-9]{32}$")


@router.post("/cn/v1/courses/{course_id}/lecture-file")
def course_lecture_file(course_id: str, payload: LectureFile, response: Response):
    from deeptutor.services.cn_study import reader, training

    store = _doubts(response)
    response.headers["Cache-Control"] = "no-store"
    try:
        return reader.lecture_file(store, course_id, payload.book)
    except training.SourceUnavailable as exc:
        raise HTTPException(410, "SOURCE_UNAVAILABLE") from exc
    except LookupError as exc:
        raise HTTPException(404, "UNKNOWN_UPLOAD") from exc
    except RevisionConflict as exc:
        raise HTTPException(409, "CHECK_ACTIVE_TEST") from exc
    except (ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
        raise HTTPException(422, "MATERIAL_UNAVAILABLE") from exc


class ReaderPage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    book: str = Field(pattern="^[a-f0-9]{32}$")
    page: int = Field(default=0, ge=0, le=100000, strict=True)


@router.post("/cn/v1/courses/{course_id}/reader")
def course_reader(course_id: str, payload: ReaderPage, response: Response):
    from deeptutor.services.cn_study import reader, training

    store = _doubts(response)
    try:
        return reader.read(store, course_id, **payload.model_dump())
    except training.SourceUnavailable as exc:
        raise HTTPException(410, "SOURCE_UNAVAILABLE") from exc
    except LookupError as exc:
        raise HTTPException(404, "UNKNOWN_PAGE") from exc
    except RevisionConflict as exc:
        raise HTTPException(409, "CHECK_ACTIVE_TEST") from exc
    except (ValueError, RuntimeError, OSError, sqlite3.Error) as exc:
        raise HTTPException(422, "PAGE_UNAVAILABLE") from exc


class MaterialAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    text: str = Field(min_length=1, max_length=100)
    confidence: int = Field(ge=0, le=2, strict=True)


class MaterialTestCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["view", "start", "submit", "plan", "review", "cancel"]
    book: str = Field(default="", pattern="^(?:[a-f0-9]{32})?$")
    revision: str = Field(default="", pattern="^(?:[a-f0-9]{32})?$")
    count: int = Field(default=3, ge=1, le=5, strict=True)
    minutes: int = Field(default=10, ge=2, le=60, strict=True)
    answers: list[MaterialAnswer] = Field(default_factory=list, max_length=5)


@router.post("/cn/v1/courses/{course_id}/self-test")
def course_self_test(course_id: str, payload: MaterialTestCommand, response: Response):
    from deeptutor.services.cn_study import material_test, training

    store = _doubts(response)
    try:
        return material_test.command(store, course_id, **payload.model_dump())
    except training.SourceUnavailable as exc:
        raise HTTPException(410, "SOURCE_UNAVAILABLE") from exc
    except LookupError as exc:
        raise HTTPException(404, "UNKNOWN_BOOK") from exc
    except RevisionConflict as exc:
        raise HTTPException(409, "CHECK_ACTIVE_TEST") from exc
    except ValueError as exc:
        raise HTTPException(422, "INVALID_TEST") from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "STUDY_UNAVAILABLE") from exc


class AgentCommand(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["create", "advance", "confirm", "retry", "cancel"]
    request_id: UUID
    id: str = Field(default="", pattern="^[a-f0-9]{32}$")
    revision: int = Field(default=0, ge=0, strict=True)
    text: str = Field(default="", max_length=500)
    citation_id: str = Field(default="", pattern="^(?:[a-f0-9]{32})?$")
    step_limit: int = Field(default=12, ge=1, le=12, strict=True)


def _agents(response: Response, course_id: str, cmd: AgentCommand | None = None):
    store = _doubts(response)
    from deeptutor.services.cn_study import workflow

    try:
        if cmd is None:
            return workflow.latest(store, course_id, include_samples=True)
        return workflow.run(store, course_id, cmd.model_dump(mode="json"))
    except RevisionConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404) from exc
    except ValueError as exc:
        raise HTTPException(422, "INVALID_STUDY_REQUEST") from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "STUDY_UNAVAILABLE") from exc


@router.get("/cn/v1/courses/{course_id}/agents")
def current_study_task(course_id: str, response: Response):
    return _agents(response, course_id)


@router.post("/cn/v1/courses/{course_id}/agents")
def dispatch_study_step(course_id: str, payload: AgentCommand, response: Response):
    return _agents(response, course_id, payload)


@router.post("/cn/v1/courses/{course_id}/materials")
def upload_course_material(course_id: str, response: Response, revision: int = Query(ge=1),
                           file: UploadFile = File(...)):
    from deeptutor.services.cn_study import course_files

    store = _doubts(response)
    try:
        data = file.file.read(course_files.MAX_BYTES + 1)
        if len(data) > course_files.MAX_BYTES:
            raise HTTPException(413, "MATERIAL_TOO_LARGE")
        return course_files.upload(store, course_id, revision, file.filename or "", data)
    except RevisionConflict as exc:
        raise HTTPException(409, "STALE_COURSE") from exc
    except LookupError as exc:
        raise HTTPException(404, "MATERIAL_UNAVAILABLE") from exc
    except ValueError as exc:
        raise HTTPException(422, "INVALID_MATERIAL") from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "STUDY_UNAVAILABLE") from exc


class TrendSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[str] = Field(min_length=1, max_length=12)
    minutes: int = Field(ge=3, le=180, strict=True)


@router.post("/cn/v1/study-trends")
def study_trends(response: Response, payload: TrendSelection):
    from deeptutor.services.cn_study import team

    store = _doubts(response)
    try:
        return team.trends(store, payload.ids, payload.minutes)
    except RevisionConflict as exc:
        raise HTTPException(409, "COURSE_BUSY_OR_CHANGED") from exc
    except LookupError as exc:
        raise HTTPException(404, "COURSE_UNAVAILABLE") from exc
    except ValueError as exc:
        raise HTTPException(422, "INVALID_SELECTION") from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "STUDY_UNAVAILABLE") from exc


@router.get("/cn/v1/courses/{course_id}/team/history")
def course_team_history(response: Response, course_id: str):
    from deeptutor.services.cn_study import team_memory

    store = _doubts(response)
    try:
        return team_memory.history(store, course_id)
    except RevisionConflict as exc:
        raise HTTPException(409, "COURSE_BUSY_OR_CHANGED") from exc
    except LookupError as exc:
        raise HTTPException(404, "COURSE_UNAVAILABLE") from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "STUDY_UNAVAILABLE") from exc


class RecallCommand(BaseModel):
    model_config = ConfigDict(extra="forbid")
    receipt: str = Field(pattern=r"^[a-f0-9]{32}$")
    action: Literal["open", "submit", "reveal"]
    revision: int = Field(ge=0, strict=True)
    answer: str = Field(default="", max_length=120)


@router.post("/cn/v1/courses/{course_id}/team/recall")
def course_recall(response: Response, course_id: str, payload: RecallCommand):
    from deeptutor.services.cn_study import recall

    store = _doubts(response)
    try:
        return recall.command(store, course_id, **payload.model_dump())
    except RevisionConflict as exc:
        raise HTTPException(409, "COURSE_BUSY_OR_CHANGED") from exc
    except LookupError as exc:
        raise HTTPException(404, "COURSE_UNAVAILABLE") from exc
    except ValueError as exc:
        raise HTTPException(422, "RECALL_INVALID") from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "STUDY_UNAVAILABLE") from exc


class TeamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=500)
    use_model: bool = Field(default=False, strict=True)
    others: list[str] = Field(default_factory=list, max_length=3)
    minutes: int = Field(default=20, ge=3, le=180, strict=True)
    code: str = Field(default="", max_length=4000)


@router.post("/cn/v1/courses/{course_id}/team")
def course_team(response: Response, course_id: str, payload: TeamRequest, request: Request):
    from deeptutor.services.cn_study import team, team_ai

    store = _doubts(response)
    if payload.use_model:
        provider = team_ai.provider
        origin = getattr(provider, "browser_origin", None)
        if (not getattr(provider, "personal", False) or get_current_user().id != "local-admin"
                or not origin or request.headers.get("origin") != origin):
            raise HTTPException(403, "CLOUD_NOT_AVAILABLE")
    try:
        return team.run(store, course_id, **payload.model_dump())
    except RevisionConflict as exc:
        raise HTTPException(409, "COURSE_BUSY_OR_CHANGED") from exc
    except LookupError as exc:
        raise HTTPException(404, "COURSE_UNAVAILABLE") from exc
    except ValueError as exc:
        raise HTTPException(422, "INVALID_TEAM_REQUEST") from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "STUDY_UNAVAILABLE") from exc


class TeamStreamRequest(TeamRequest):
    native: bool = Field(default=False, strict=True)


@router.post("/cn/v1/courses/{course_id}/team/stream")
def stream_team(response: Response, course_id: str, payload: TeamStreamRequest, request: Request):
    from deeptutor.services.cn_study import team, team_ai
    store = _doubts(response)
    provider = team_ai.provider
    origin = getattr(provider, "browser_origin", None)
    personal = getattr(provider, "personal", False)
    if (payload.native and (not callable(getattr(provider, "generate", None))
                            or (personal and not payload.use_model))) or (
            payload.use_model and (not personal or get_current_user().id != "local-admin"
                                   or not origin or request.headers.get("origin") != origin)):
        raise HTTPException(403, "CLOUD_NOT_AVAILABLE")

    async def frames():
        try:
            async for frame in team.stream(store, course_id, **payload.model_dump()):
                yield "data: " + json.dumps(frame, ensure_ascii=False) + "\n\n"
        except Exception as exc:
            status = (409 if isinstance(exc, RevisionConflict) else 404 if isinstance(exc, LookupError)
                      else 422 if isinstance(exc, ValueError) else 503)
            yield 'data: {"type":"error","status":%d}\n\n' % status
    return StreamingResponse(frames(), media_type="text/event-stream",
                             headers={"Cache-Control":"private, no-store, no-transform","X-Accel-Buffering":"no"})


class LessonCommand(BaseModel):
    cloud: bool = Field(default=False, strict=True)
    follow_up: bool = Field(default=False, strict=True)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    action: Literal["ask", "advance", "practice", "open_practice", "subjective", "hint", "revise", "submit", "cancel"]
    request_id: UUID
    id: str = Field(default="", pattern="^[a-f0-9]{32}$")
    revision: int = Field(default=0, ge=0, strict=True)
    question: str = Field(default="", max_length=500)
    minutes: int = Field(default=15, ge=3, le=180, strict=True)
    answer: str = Field(default="", max_length=1200)
    citation_id: str = Field(default="", pattern="^[a-f0-9]{32}$")


def _lesson(response, course_id, cmd=None):
    from deeptutor.services.cn_study import live_study

    store = _doubts(response)
    try:
        if cmd is None:
            return live_study.latest(store, course_id)
        return live_study.command(store, course_id, cmd.model_dump(mode="json"))
    except RevisionConflict as exc:
        raise HTTPException(409, "LESSON_CHANGED") from exc
    except LookupError as exc:
        raise HTTPException(404, "LESSON_UNAVAILABLE") from exc
    except ValueError as exc:
        raise HTTPException(422, "INVALID_LESSON") from exc
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(503, "STUDY_UNAVAILABLE") from exc


@router.get("/cn/v1/courses/{course_id}/lesson")
def latest_lesson(response: Response, course_id: str):
    return _lesson(response, course_id)


@router.post("/cn/v1/courses/{course_id}/lesson")
def run_lesson(response: Response, course_id: str, payload: LessonCommand, request: Request):
    if payload.cloud:
        from deeptutor.services.cn_study import lesson_agents
        origin = getattr(lesson_agents.provider, "browser_origin", None)
        if not origin or request.headers.get("origin") != origin:
            raise HTTPException(403, "CLOUD_NOT_AVAILABLE")
    return _lesson(response, course_id, payload)


@router.post("/cn/v1/courses/{course_id}/lesson/stream")
def stream_lesson(response: Response, course_id: str, payload: LessonCommand, request: Request):
    from deeptutor.services.cn_study import live_study,lesson_agents
    if payload.action!="ask":
        raise HTTPException(422,"ASK_REQUIRED")
    origin=getattr(lesson_agents.provider,"browser_origin",None)
    if payload.cloud and (not origin or request.headers.get("origin")!=origin):
        raise HTTPException(403,"CLOUD_NOT_AVAILABLE")
    store=_doubts(response)

    def frames():
        try:
            for frame in live_study.stream(store,course_id,payload.model_dump(mode="json")):
                yield "data: "+json.dumps(frame,ensure_ascii=False)+"\n\n"
        except Exception as exc:
            status=409 if isinstance(exc,RevisionConflict) else 404 if isinstance(exc,LookupError) else 422 if isinstance(exc,ValueError) else 503
            yield 'data: {"type":"error","status":%d}\n\n' % status
    return StreamingResponse(frames(),media_type="text/event-stream",
                             headers={"Cache-Control":"private, no-store, no-transform","X-Accel-Buffering":"no"})


def _joint_stream(solve, args, slots):
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue()
    import threading
    stopped = threading.Event()

    def progress(stage):
        if stopped.is_set():
            raise RuntimeError("DISCONNECTED")
        loop.call_soon_threadsafe(queue.put_nowait, stage if isinstance(stage, dict) else {"stage": stage})

    async def worker():
        from deeptutor.services.cn_study.photo_qa import InvalidPhoto
        try:
            result = await asyncio.to_thread(solve, *args, progress)
            event = {"result": result}
        except InvalidPhoto:
            event = {"error": 415}
        except RevisionConflict:
            event = {"error": 409}
        except PermissionError:
            event = {"error": 429}
        except LookupError:
            event = {"error": 404}
        except Exception:
            event = {"error": 502}
        finally:
            slots.release()
        await queue.put(event)

    job = asyncio.create_task(worker())

    async def frames():
        try:
            while True:
                frame = await queue.get()
                yield json.dumps(frame) + "\n"
                if "result" in frame or "error" in frame:
                    break
        finally:
            stopped.set()
            if job.done():
                job.result()

    return StreamingResponse(frames(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"})


@router.post("/cn/v1/courses/{course_id}/photo-question")
async def photo_question(course_id: str, request: Request, response: Response):
    from deeptutor.services.cn_study import photo_qa

    store = _doubts(response)
    model = photo_qa.provider
    if (model is None or get_current_user().id != "local-admin"
            or request.headers.get("origin") != model.origin
            or request.headers.get("x-study-photo") != "confirmed"):
        raise HTTPException(403)
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415)
    if not photo_qa.slots.acquire(blocking=False):
        raise HTTPException(503)
    streaming = False
    try:
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 3 * 1024 * 1024:
                raise HTTPException(413)
            body.extend(chunk)
        try:
            import base64
            data = json.loads(body)
            continuation = None
            guidance = "auto"
            transcribe = False
            checked = ""
            if request.headers.get("x-study-joint") == "confirmed" and isinstance(data, dict):
                guidance = data.pop("guidance", "auto")
                if guidance not in ("auto", "steps", "hint"):
                    raise ValueError
                transcribe = data.pop("transcribe", False)
                checked = data.pop("checked", "")
                if (not isinstance(transcribe, bool) or not isinstance(checked, str)
                        or len(checked) > 3000 or (checked and not checked.strip())
                        or (checked and transcribe) or ((checked or transcribe) and not data.get("image"))):
                    raise ValueError
            if (request.headers.get("x-study-joint") == "confirmed"
                    and isinstance(data, dict) and "continuation" in data):
                continuation = data.pop("continuation")
                if (not isinstance(continuation, str) or len(continuation) != 32
                        or any(c not in "0123456789abcdef" for c in continuation)):
                    raise ValueError
            if (not isinstance(data, dict) or set(data) != {"image", "book", "question"}
                    or not all(isinstance(v, str) for v in data.values())
                    or len(data["book"]) > 100 or len(data["question"]) > 500):
                raise ValueError
            raw = base64.b64decode(data["image"], validate=True)
        except (ValueError, RecursionError) as exc:
            raise HTTPException(400) from exc
        if len(raw) > photo_qa.MAX_BYTES:
            raise HTTPException(413)
        if request.headers.get("x-study-joint") == "confirmed":
            if not raw and not data["question"].strip():
                raise HTTPException(400)
            from functools import partial
            stream = _joint_stream(partial(photo_qa.solve, continuation=continuation,
                                           transcribe=transcribe, checked=checked.strip(), guidance=guidance),
                (store, course_id, data["book"], data["question"], raw, model), photo_qa.slots)
            streaming = True
            return stream
        try:
            return await asyncio.to_thread(photo_qa.solve, store, course_id, data["book"],
                                           data["question"], raw, model)
        except photo_qa.InvalidPhoto as exc:
            raise HTTPException(415) from exc
        except RevisionConflict as exc:
            raise HTTPException(409) from exc
        except PermissionError as exc:
            raise HTTPException(429) from exc
        except LookupError as exc:
            raise HTTPException(404) from exc
        except Exception as exc:
            raise HTTPException(502, "PHOTO_UNAVAILABLE") from exc
    finally:
        if not streaming:
            photo_qa.slots.release()


class HomeHistory(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ident: UUID | None = None
    delete: bool = Field(False, strict=True)


class HomeQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    ident: UUID
    revision: int = Field(ge=0, strict=True)
    question: str = Field(min_length=1, max_length=2000)
    materials: bool = Field(False, strict=True)
    strategy: Literal["auto", "qwen"] = "qwen"
    explain: bool = Field(False, strict=True)
    # Omitted only by clients predating per-document binding. [] means no retrieval.
    textbook_ids: list[Annotated[str, Field(min_length=1, max_length=100)]] | None = Field(
        None, max_length=1080
    )


def _dialog_access(request, response):
    from deeptutor.services.cn_study import lesson_agents
    store = _doubts(response)
    provider = lesson_agents.provider
    if (get_current_user().id != "local-admin" or not callable(getattr(provider, "chat_reply", None))
            or not getattr(provider, "personal", False) or not getattr(provider, "browser_origin", None)
            or request.headers.get("origin") != provider.browser_origin):
        raise HTTPException(403)
    return store, provider


@router.post("/cn/v1/courses/{course_id}/dialog/history")
def dialog_history(course_id: str, payload: HomeHistory, request: Request, response: Response):
    from deeptutor.services.cn_study import home_chat
    store, _ = _dialog_access(request, response)
    try:
        return home_chat.history(store, course_id, str(payload.ident) if payload.ident else None, payload.delete)
    except RevisionConflict as exc:
        raise HTTPException(409) from exc
    except LookupError as exc:
        raise HTTPException(404) from exc


@router.post("/cn/v1/courses/{course_id}/dialog/stream")
async def dialog_stream(course_id: str, payload: HomeQuestion, request: Request, response: Response):
    from deeptutor.services.cn_study import home_chat
    store, provider = _dialog_access(request, response)
    if len(payload.question.encode()) > 2200:
        raise HTTPException(413)

    async def frames():
        queue = asyncio.Queue()

        async def work():
            try:
                await asyncio.wait_for(home_chat.converse(
                    store, course_id, provider, **payload.model_dump(mode="json"), publish=queue.put_nowait
                ), timeout=90)
                return
            except RevisionConflict:
                status = 409
            except LookupError:
                status = 404
            except OverflowError:
                status = 429
            except Exception:
                status = 503
            queue.put_nowait(dict(type="error", status=status))

        worker = asyncio.create_task(work())
        try:
            while True:
                frame = await queue.get()
                yield "data: " + json.dumps(frame, ensure_ascii=False) + "\n\n"
                if frame["type"] in ("error", "final"):
                    break
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    return StreamingResponse(frames(), media_type="text/event-stream",
                             headers={"Cache-Control": "private, no-store, no-transform", "X-Accel-Buffering": "no"})


class PracticeSummary(BaseModel):
    total: int
    mistakes: int
    due: int
    overdue: int
    reviewed_today: int
    next_due_at: float | None
    day_end: float
    timezone: str


class PracticeQuestion(BaseModel):
    entry: NotebookEntryItem
    state: dict
    content_workspace_id: str = ""
    content_workspace_name: str = ""


class PracticeCounts(BaseModel):
    questions: int
    mistakes: int
    reviews: int


class PracticeDailyCounts(PracticeCounts):
    date: str


class PracticeSourceCounts(PracticeCounts):
    source: str


class PracticeAnalytics(BaseModel):
    timezone: str
    days: int
    start_date: str
    end_date: str
    updated_at: float
    daily: list[PracticeDailyCounts]
    sources: list[PracticeSourceCounts]
    totals: PracticeCounts


class AnswerRequest(BaseModel):
    answer: str = Field(default="", max_length=20000)


class ReviewRequest(AnswerRequest):
    self_report: bool = False
    request_id: str = Field(min_length=16, max_length=100, pattern=r"^[a-zA-Z0-9_-]+$")
    version: int = Field(ge=0)
    rating: Rating


class CommitRequest(BaseModel):
    token: str = Field(min_length=32, max_length=32, pattern=r"^[a-f0-9]+$")


def _validate_timezone(timezone: str) -> tuple[float, float]:
    try:
        return day_bounds(timezone, time.time())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


async def _entry(entry_id: int) -> dict:
    store = get_sqlite_session_store()
    if not await asyncio.to_thread(PracticeStore(store.db_path).is_visible, entry_id):
        raise HTTPException(404, "Question not found")
    entry = await store.get_notebook_entry(entry_id)
    if entry is None:
        raise HTTPException(404, "Question not found")
    return entry


@router.get("/summary", response_model=PracticeSummary)
async def summary(timezone: str = "UTC"):
    store = get_sqlite_session_store()
    try:
        return await asyncio.to_thread(PracticeStore(store.db_path).overview, timezone)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/queue", response_model=list[PracticeQuestion])
async def queue(
    timezone: str = "UTC",
    category_id: int | None = None,
    limit: int = Query(default=20, ge=1, le=100),
):
    store = get_sqlite_session_store()
    practice = PracticeStore(store.db_path)
    try:
        ids = await asyncio.to_thread(practice.queue, timezone, category_id, limit)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    from deeptutor.services.workspace.context import current_workspace_id

    questions = []
    for entry_id in ids:
        entry = await store.get_notebook_entry(entry_id)
        if entry:
            questions.append(
                {
                    "entry": entry,
                    "state": await asyncio.to_thread(practice.state, entry_id),
                    "content_workspace_id": current_workspace_id(),
                }
            )
    return questions


@router.get("/analytics", response_model=PracticeAnalytics)
async def practice_analytics(timezone: str = "UTC", days: int = 30):
    _validate_timezone(timezone)
    if days not in {7, 30, 90}:
        raise HTTPException(422, "Days must be 7, 30, or 90")
    store = get_sqlite_session_store()
    try:
        return await asyncio.to_thread(PracticeStore(store.db_path).analytics, timezone, days)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/questions/{entry_id}", response_model=PracticeQuestion)
async def practice_question(entry_id: int):
    entry = await _entry(entry_id)
    state = await asyncio.to_thread(
        PracticeStore(get_sqlite_session_store().db_path).state, entry_id
    )
    return {"entry": entry, "state": state}


@router.post("/questions/{entry_id}/check")
async def check(entry_id: int, payload: AnswerRequest):
    entry = await _entry(entry_id)
    return {"correct": check_answer(entry, payload.answer)}


@router.post("/questions/{entry_id}/review")
async def review(entry_id: int, payload: ReviewRequest):
    try:
        return await asyncio.to_thread(
            PracticeStore(get_sqlite_session_store().db_path).review,
            entry_id,
            payload.request_id,
            payload.version,
            payload.rating,
            payload.answer,
            self_report=payload.self_report,
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ReviewConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/import/template")
async def import_template(format: Literal["csv", "xlsx"] = "csv"):
    rows = [
        [
            "question",
            "question_type",
            "A",
            "B",
            "C",
            "D",
            "correct_answer",
            "explanation",
            "tags",
            "user_answer",
        ],
        ["2 + 2 = ?", "single_choice", "3", "4", "5", "6", "B", "2 + 2 = 4", "Math,Addition", ""],
        [
            "Select the prime numbers",
            "multi_choice",
            "2",
            "3",
            "4",
            "6",
            "A,B",
            "2 and 3 are prime",
            "Math",
            "",
        ],
        ["The Earth orbits the Sun", "true_false", "", "", "", "", "true", "", "Science", ""],
        [
            "Explain photosynthesis",
            "short_answer",
            "",
            "",
            "",
            "",
            "Plants convert light into chemical energy.",
            "",
            "Biology",
            "",
        ],
    ]
    if format == "xlsx":
        from openpyxl import Workbook

        book = Workbook()
        for row in rows:
            book.active.append(row)
        output = io.BytesIO()
        book.save(output)
        book.close()
        data = output.getvalue()
        media = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        output = io.StringIO(newline="")
        csv.writer(output).writerows(rows)
        data, media = output.getvalue().encode("utf-8-sig"), "text/csv"
    return Response(
        data,
        media_type=media,
        headers={"Content-Disposition": f'attachment; filename="practice-template.{format}"'},
    )


class StudyAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=3000)
    answer: str = Field(min_length=1, max_length=20000)
    course: str = Field(min_length=1, max_length=100)
    target: Literal["bank", "mistakes"]


@router.post("/study-answer")
def save_study_answer(payload: StudyAnswer):
    """Reuse the question bank's scoped import, deduplication and mistake scheduling."""
    repo = PracticeStore(get_sqlite_session_store().db_path)
    question = normalize_question({
        "question": payload.question,
        "answer": payload.answer,
        "question_type": "short_answer",
        "tags": ["拍题问答", payload.course],
    })
    token = repo.stage_import("拍题问答", payload.target, [question])
    return repo.commit_import(token, single_entry=True)


@router.post("/import/preview")
async def import_preview(
    file: UploadFile = File(...),
    target: Literal["bank", "mistakes"] = Form("bank"),
):
    try:
        data = await file.read(MAX_BYTES + 1)
        parsed = await asyncio.to_thread(preview, data, file.filename or "")
    except (ValueError, UnicodeError, OSError, zipfile.BadZipFile, KeyError, ParseError) as exc:
        raise HTTPException(422, str(exc)) from exc
    finally:
        await file.close()
    token = None
    if not parsed["errors"]:
        token = await asyncio.to_thread(
            PracticeStore(get_sqlite_session_store().db_path).stage_import,
            file.filename or "",
            target,
            parsed["questions"],
        )
    return {
        "token": token,
        "total": len(parsed["questions"]) + len(parsed["errors"]),
        "valid": len(parsed["questions"]),
        "errors": parsed["errors"],
        "samples": parsed["questions"][:5],
    }


@router.post("/import/commit")
async def import_commit(payload: CommitRequest):
    try:
        return await asyncio.to_thread(
            PracticeStore(get_sqlite_session_store().db_path).commit_import, payload.token
        )
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
