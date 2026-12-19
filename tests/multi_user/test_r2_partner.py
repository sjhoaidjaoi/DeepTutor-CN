"""Real identity files, SQLite schedules and queue. Only Partner computation is offline."""
import asyncio
from dataclasses import replace
import os
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from deeptutor.multi_user import identity, partner_access, revocation
from deeptutor.multi_user.campus import active_user, job_identity
from deeptutor.multi_user.paths import user_context
from deeptutor.partners.bus.queue import MessageBus
from deeptutor.partners.channels.base import deliver_outbound
from deeptutor.services import partners
from deeptutor.services.cron.executor import execute_job
from deeptutor.services.cron.service import CronOwner, CronSchedule, CronService


@pytest.fixture
def scheduled(mu_isolated_root, monkeypatch):
    revocation.initialize()
    identity.save_user("admin", "fixture")
    uid = identity.save_user("alice", "fixture", preset="learner")["id"]
    identity.save_user("bob", "fixture", preset="learner")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    actor = job_identity(uid)
    runner = SimpleNamespace(bus=MessageBus(), process_message=AsyncMock(return_value="answer"))
    config = SimpleNamespace(owner_id=uid)
    instance = SimpleNamespace(running=True, runner=runner)
    manager = SimpleNamespace(load_config=lambda _: config, owner_id=lambda _: uid,
                              get_partner=lambda _: instance)
    monkeypatch.setattr(partner_access, "_manager", lambda: manager)
    monkeypatch.setattr(partners, "get_partner_manager", lambda: manager)
    service = CronService(mu_isolated_root / "jobs.db", on_job=execute_job)
    with user_context(actor):
        job = service.add_job(name="test", message="private", schedule=CronSchedule(
            kind="every", every_seconds=600), owner=CronOwner(
                kind="partner", partner_id="p", channel="web", session_key="web:a"))
        assert service.get_job(job.id).owner.user_id == uid
        assert job.owner.generation == actor.generation and job.created_at_ms
    return service, job, runner, actor, config


@pytest.mark.asyncio
async def test_owner_and_queue(scheduled):
    service, job, runner, actor, _ = scheduled
    with user_context(job_identity(identity.get_user("bob")["id"])):
        assert not service.list_jobs() and not service.get_job(job.id)
        assert not service.cancel_job(job.id)
        with pytest.raises(PermissionError):
            service.add_job(name="x", message="x", schedule=job.schedule, owner=job.owner)
        with pytest.raises(KeyError):
            service.edit_job(job.id, name="x", message="x", schedule=job.schedule,
                             owner_key=job.owner.key, session_key=job.owner.session_key)
    assert await execute_job(job) == ("ok", None)
    assert runner.process_message.call_args.args[0].actor == actor
    msg = await runner.bus.consume_outbound()
    channel = AsyncMock()
    await deliver_outbound(channel, msg)
    identity.set_password("alice", "new")
    with pytest.raises(PermissionError):
        await deliver_outbound(channel, msg)
    channel.send.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["disabled", "deleted", "recreated", "password",
                                     "transfer", "legacy", "process"])
async def test_revoke_and_restart(scheduled, change, mu_isolated_root):
    service, job, runner, actor, config = scheduled
    if change == "disabled":
        identity.set_disabled("alice", True)
    elif change in ("deleted", "recreated"):
        identity.delete_user("alice")
        if change == "recreated":
            assert identity.save_user("alice", "new")["id"] != actor.id
    elif change == "password":
        identity.set_password("alice", "new")
    elif change == "transfer":
        config.owner_id = identity.get_user("bob")["id"]
    elif change == "legacy":
        from dataclasses import asdict
        job.owner = replace(job.owner, generation=None)
        service.repository.upsert(asdict(job))
    else:
        subprocess.run([sys.executable, "-c",
                        "from deeptutor.multi_user.identity import set_disabled; "
                        "assert set_disabled('alice', True)"],
                       env=dict(os.environ, DEEPTUTOR_HOME=str(mu_isolated_root)), check=True)
    assert (await execute_job(job))[0] == "skipped"
    restarted = CronService(service.store_path, on_job=execute_job)
    await restarted.start()
    try:
        assert not restarted.repository.list_payloads()
        runner.process_message.assert_not_called()
    finally:
        await restarted.stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("wait", [False, True])
async def test_revoke_during_runner(scheduled, wait):
    service, job, runner, actor, _ = scheduled

    async def process(*args, **kwargs):
        assert active_user() == actor
        identity.set_disabled("alice", True)
        if wait:
            await asyncio.Event().wait()
        return "must not publish"

    runner.process_message.side_effect = process
    await asyncio.wait_for(service._run_job(job), timeout=5)
    runner.process_message.assert_awaited_once()
    assert not runner.bus.outbound_size and not service.repository.list_payloads()
