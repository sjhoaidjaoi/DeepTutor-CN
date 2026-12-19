"""Assemble installed modules without changing their authentication policies."""

from fastapi import Depends, FastAPI, HTTPException, WebSocketException
from starlette.requests import HTTPConnection

from deeptutor.multi_user.campus import campus

from deeptutor.api.router_loader import RouterLoader
from deeptutor.modules.catalog import manifests, module_enabled


# SCOPE-01 candidates. Retain the installed routers and their personal-mode
# policy, but do not publish unaccepted campus surfaces via eager or lazy mounts.
_PENDING_ROUTERS = frozenset({
    "calendar", "task_board", "mastery_path", "reading", "reading_extensions",
    "learning_journal", "book", "co_writer", "memory", "personas", "practice",
    "question", "question_notebook", "quiz_judge", "partners", "partner_groups",
    "visualizers", "voice", "video_learning",
})


async def _pending_acceptance(connection: HTTPConnection) -> None:
    if not campus():
        return
    if connection.scope["type"] == "websocket":
        raise WebSocketException(code=1008, reason="Pending campus acceptance")
    raise HTTPException(status_code=403, detail="Pending campus acceptance")


def mount_module_routes(app: FastAPI, loader: RouterLoader) -> None:
    from deeptutor.api.routers.auth import require_admin, require_auth, require_learning_surface

    policies = {
        "public": [],
        "authenticated": [Depends(require_auth)],
        "learning": [Depends(require_learning_surface)],
        "admin": [Depends(require_admin)],
    }
    routes = [
        route
        for name, module in manifests().items()
        if module_enabled(name)
        for route in module["routes"]
    ]
    unavailable = tuple(
        prefix
        for name, row in manifests().items()
        if not module_enabled(name)
        for prefix in row.get("http_paths", [])
    )
    for route in sorted(routes, key=lambda row: row["order"]):
        dependencies = policies[route["auth"]]
        router = route["reference"].split(":")[0].rsplit(".", 1)[-1]
        if router in _PENDING_ROUTERS:
            dependencies = [Depends(_pending_acceptance), *dependencies]
        loader.include(
            route["reference"],
            **route["options"],
            exclude_paths=unavailable,
            dependencies=dependencies,
        )
    loader.include(
        "deeptutor.api.routers.modules:router",
        prefix="/api/modules",
        tags=["modules"],
        dependencies=[Depends(require_auth)],
    )
