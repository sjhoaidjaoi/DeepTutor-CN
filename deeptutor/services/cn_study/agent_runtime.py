"""One closed, local capability invocation per checkpoint, without model or plugin discovery."""
import asyncio
from inspect import isawaitable

from deeptutor.agents._shared.capability_result import emit_capability_result
from deeptutor.core.capability_protocol import CapabilityManifest, TurnCapability
from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEventType
from deeptutor.core.tool_protocol import BaseTool, ToolDefinition, ToolResult
from deeptutor.runtime.registry.capability_registry import CapabilityRegistry
from deeptutor.runtime.registry.tool_registry import ToolRegistry
from deeptutor.runtime.stream_bus import StreamBus


class LocalTool(BaseTool):
    def __init__(self, step, work):
        self.step = step
        self.work = work

    def get_definition(self):
        return ToolDefinition(name="course_" + self.step, description="课程学习 · " + self.step)

    async def execute(self, **kwargs):
        # Work and connection are request-local. No tool arguments from the client.
        value = self.work()
        return ToolResult(content=await value if isawaitable(value) else value)


class Specialist(TurnCapability):
    def __init__(self, role, tool):
        self.manifest = CapabilityManifest(name="study_" + role, description="课程学习",
                                           stages=[tool.step], tools_used=[tool.name])
        self.tools = ToolRegistry()
        self.tools.register(tool)

    async def run(self, context, stream):
        tool, = self.manifest.tools_used
        if context.active_capability != self.name or context.allowed_builtin_tools != [tool]:
            raise PermissionError
        async with stream.stage(self.stages[0], source=self.name):
            result = await self.tools.execute(tool)
        await emit_capability_result(stream, {"response": result.content}, source=self.name)


async def _invoke(task, role, step, work):
    registry = CapabilityRegistry()
    registry.register(lambda: Specialist(role, LocalTool(step, work)))
    name = "study_" + role
    # Use only this registry's local catalog. get() would also discover external plugins.
    agent = registry.catalog.create("turn", name)
    ctx = UnifiedContext(session_id=task["id"], active_capability=name, language="zh",
                         ui_language="zh", enabled_tools=[], allowed_builtin_tools=["course_" + step])
    bus = StreamBus()
    try:
        await agent.run(ctx, bus)
    finally:
        await bus.close()
    responses = [event.metadata["response"] async for event in bus.subscribe()
                 if event.type == StreamEventType.RESULT and event.source == name]
    summary, = responses
    return summary


async def collaborate(role, step, work, *, task_id="cn06g"):
    """Run an async role with only a summary on its private stream bus."""
    result = []

    async def run():
        result.append(await work())
        return "课程步骤完成"

    await _invoke({"id": task_id}, role, step, run)
    return result[0]


def dispatch(task, role, step, work):
    # Synchronous FastAPI handler runs in a worker. Never move SQLite handles between threads.
    return asyncio.run(_invoke(task, role, step, work))

