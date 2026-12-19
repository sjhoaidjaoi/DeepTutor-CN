import pytest

from deeptutor.api.routers.knowledge import RetrievalPreviewRequest, kb_retrieval_preview
from deeptutor.core.errors import AccessError


@pytest.mark.asyncio
async def test_unassigned_knowledge_base_is_rejected_before_opening_retrieval(as_user, monkeypatch):
    from deeptutor.services.rag import service

    def unexpected_service(*_args, **_kwargs):
        pytest.fail("The denied resource must not reach RAGService.")

    monkeypatch.setattr(service, "RAGService", unexpected_service)
    with as_user("u_phase029_reader", role="user"):
        with pytest.raises(AccessError) as error:
            await kb_retrieval_preview(
                "admin:kb:other-account-course", RetrievalPreviewRequest(query="HTTP 429"),
            )
    assert error.value.status_code == 403
