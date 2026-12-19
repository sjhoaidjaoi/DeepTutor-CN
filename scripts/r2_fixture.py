"""Offline engine for scripts.r2_browser only. Never imported by the application."""
import asyncio
import os
from pathlib import Path

if os.environ.get("R2_LOOPBACK_FIXTURE") != "1" or os.environ.get("CAMPUS_MODEL_STOP") != "1":
    raise RuntimeError("Requires isolated R2 fixture")

from deeptutor.api.main import app
from deeptutor.api.routers import knowledge
from deeptutor.core.stream import StreamEvent, StreamEventType as Kind
from deeptutor.runtime.turn_engine import TurnEngine


async def offline(self, context):
    text = context.user_message
    if "Explain replay-safe" in text:
        ask = {"questions": [{"id": "q1", "prompt": "Continue?", "allow_free_text": True,
                              "placeholder": "Your answer", "options": [], "multi_select": False}]}
        yield StreamEvent(Kind.THINKING, source="chat", content="Preparing question")
        yield StreamEvent(Kind.TOOL_RESULT, source="chat", content="Continue?",
                          metadata={"tool_call_id": "q1", "tool_name": "ask_user",
                                    "tool_metadata": {"ask_user": ask}})
        yield StreamEvent(Kind.WAIT_FOR_INPUT, source="chat", content="Continue?",
                          metadata={"ask_user": ask, "tool_call_id": "q1"})
        reply = await context.runtime.wait_for_user_reply()
        assert "Continue" in str(reply)
        yield StreamEvent(Kind.CONTENT, source="chat", content="Answer received")
    elif "R2search" in text:
        from deeptutor.tools.rag_tool import rag_search
        from deeptutor.multi_user.knowledge_access import current_kb_manager

        kb = Path(current_kb_manager().base_dir) / "r2docs"
        for _ in range(120):
            if list(kb.rglob("docstore.json")):
                break
            await asyncio.sleep(.2)
        results = await rag_search("private study", "r2docs", provider="llamaindex", rewrite=False)
        assert results["content"] and results["sources"]
        source = Path(results["sources"][0]["source"]).name
        answer = results["content"] + f"\n\n[R2Citation](/api/knowledge-bases/r2docs/file-preview-text/{source})"
        yield StreamEvent(Kind.CONTENT, source="chat", content=answer)
    else:
        yield StreamEvent(Kind.CONTENT, source="chat", content="R2stream")
        if "long turn" in text:
            # Synchronize with the actual browser reload, not wall-clock latency.
            barrier = Path(os.environ["R2_RESUME_PATH"])
            turn_id = context.metadata["turn_id"]
            assert turn_id and turn_id.replace("_", "").replace("-", "").isalnum()
            barrier = barrier.with_name(f"resume-{turn_id}")
            barrier.with_suffix(".start").touch(exist_ok=False)
            print("F1 engine entry", barrier.name, flush=True)
            for suffix in ("", ".finish"):
                for _ in range(400):
                    if barrier.with_suffix(suffix).exists():
                        break
                    await asyncio.sleep(0.1)
                else:
                    raise TimeoutError("No loopback browser acknowledgement")
                if not suffix:
                    yield StreamEvent(Kind.CONTENT, source="chat", content=" resumed")
        else:
            await asyncio.sleep(60 if "hold" in text or "cancellable" in text else 1)
        yield StreamEvent(Kind.CONTENT, source="chat", content=" complete")
    yield StreamEvent(Kind.DONE, source="chat")


from llama_index.core import Settings
from llama_index.core.embeddings import MockEmbedding
from deeptutor.services.parsing.service import ParseService
from deeptutor.services.rag.pipelines.llamaindex.pipeline import LlamaIndexPipeline


async def local_embedding(self):
    assert isinstance(Settings.embed_model, MockEmbedding)


Settings.embed_model = MockEmbedding(embed_dim=4)
LlamaIndexPipeline._configure_settings = lambda self: None
LlamaIndexPipeline._verify_embedding_connectivity = local_embedding
ParseService.active_engine = lambda self: "text_only"
TurnEngine.execute = offline
knowledge._assert_provider_ready = lambda *args, **kwargs: None
