import pytest

from deeptutor.multi_user import identity, revocation
from deeptutor.multi_user.campus import job_identity
from deeptutor.multi_user.paths import user_context
from deeptutor.services import chat_hints, mastery_hints, reading_hints


@pytest.mark.asyncio
async def test_private_hints(mu_isolated_root, monkeypatch):
    revocation.initialize()
    identity.save_user("operator", "fixture")
    actors = [job_identity(identity.save_user(n, "fixture")["id"]) for n in ("a", "b")]
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")

    def keys():
        return (chat_hints._cache_key("same", 2),
                mastery_hints._cache_key("same", "kp", "anchor"),
                reading_hints._cache_key("default", "same", 2, 2))

    with user_context(actors[0]):
        prior = keys()
    with user_context(actors[1]):
        assert all(x != y for x, y in zip(prior, keys()))
    with user_context(actors[0]):
        async def revoke():
            identity.set_password("a", "new")
            return "private"
        with pytest.raises(PermissionError):
            await chat_hints._hint_cache.get_or_create(prior[0], revoke)
        assert prior[0] not in chat_hints._cache
        with pytest.raises(PermissionError):
            keys()
    with user_context(job_identity(actors[0].id)):
        assert all(x != y for x, y in zip(prior, keys()))


@pytest.mark.asyncio
async def test_caption_worker_rechecks_after_dispatch(mu_isolated_root, monkeypatch):
    from deeptutor.services.llm import image_caption_cache as cache

    revocation.initialize()
    owner = job_identity(identity.save_user("operator", "fixture")["id"])
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    original = cache.asyncio.to_thread
    target = mu_isolated_root / "late.json"

    async def dispatch(fn, *args, **kwargs):
        identity.set_disabled("operator", True)
        return await original(fn, *args, **kwargs)

    with user_context(owner):
        monkeypatch.setattr(cache.asyncio, "to_thread", dispatch)
        with pytest.raises(PermissionError):
            await cache._caption_io(owner, cache._write_caption, target, "private")
    assert not target.exists()
