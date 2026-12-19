from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest

from deeptutor.agents.math_animator.capability import MathAnimatorCapability
from deeptutor.agents.math_animator.layout_probe import geometry_review
from deeptutor.agents.math_animator.renderer import ManimRenderService
from deeptutor.agents.video_lesson.capability import VideoLessonCapability
from deeptutor.agents.video_lesson.layout_check import check_layout
from deeptutor.agents.video_lesson.runtime import build_lesson, ensure_runtime
from deeptutor.agents.visualize.capability import VisualizeCapability
from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEventType
from deeptutor.multi_user.paths import user_context
from deeptutor.runtime.orchestrator import ChatOrchestrator
from deeptutor.runtime.stream_bus import StreamBus
from tests.multi_user.test_r2_documents import students  # noqa: F401


@pytest.mark.asyncio
async def test_math_animator_and_video_lesson_blocked_across_all_layers_in_campus(
    students, tmp_path, monkeypatch
):
    def fail_subprocess(*args, **kwargs):
        raise AssertionError("Subprocess must not be spawned in campus mode")

    async def fail_async_subprocess(*args, **kwargs):
        raise AssertionError("Async subprocess must not be spawned in campus mode")

    monkeypatch.setattr(subprocess, "Popen", fail_subprocess)
    monkeypatch.setattr(subprocess, "run", fail_subprocess)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", fail_async_subprocess)

    orchestrator = ChatOrchestrator()

    with user_context(students[0]):
        # 1. Orchestrator / WS / TurnEngine dispatch rejects both capabilities cleanly
        for cap_name in ("math_animator", "video_lesson"):
            ctx = UnifiedContext(user_message="animate x^2", active_capability=cap_name)
            events = [ev async for ev in orchestrator.handle(ctx)]
            assert any(ev.type == StreamEventType.ERROR for ev in events)
            assert any(
                ev.type == StreamEventType.DONE and ev.metadata.get("status") == "failed"
                for ev in events
            )

        # 2. Direct capability calls raise PermissionError
        bus = StreamBus()
        with pytest.raises(PermissionError, match="disabled in campus mode"):
            await MathAnimatorCapability().run(UnifiedContext(user_message="hi"), bus)

        with pytest.raises(PermissionError, match="disabled in campus mode"):
            await VideoLessonCapability().run(UnifiedContext(user_message="hi"), bus)

        # 3. Visualize manim render modes rejected
        for mode in ("manim_video", "manim_image"):
            with pytest.raises(PermissionError, match="disabled in campus mode"):
                await VisualizeCapability().run(
                    UnifiedContext(
                        user_message="draw",
                        config_overrides={"render_mode": mode},
                    ),
                    bus,
                )

        # 4. Direct service/runtime/layout helpers rejected
        renderer = ManimRenderService("t1", output_dir=tmp_path / "m")
        with pytest.raises(PermissionError, match="disabled in campus mode"):
            await renderer.render(code="class S(Scene): pass", output_mode="video", quality="low")

        with pytest.raises(PermissionError, match="disabled in campus mode"):
            await geometry_review("class S(Scene): pass")

        with pytest.raises(PermissionError, match="disabled in campus mode"):
            await ensure_runtime()

        with pytest.raises(PermissionError, match="disabled in campus mode"):
            await build_lesson(tmp_path / "Lesson.tsx", tmp_path / "player.js")

        with pytest.raises(PermissionError, match="disabled in campus mode"):
            check_layout(tmp_path / "lesson.html", [0, 1])
