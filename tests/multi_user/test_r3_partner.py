import asyncio
from dataclasses import replace

import pytest

from deeptutor.multi_user import identity, revocation
from deeptutor.multi_user.campus import active_user, job_identity
from deeptutor.multi_user.execution import checkpoint
from deeptutor.multi_user.paths import user_context
from deeptutor.partners.bus.events import InboundMessage
from deeptutor.services.partners.manager import PartnerConfig, PartnerManager
from deeptutor.services.partners.runtime import PartnerRunner


class FakeChannel:
    def __init__(self):
        self.channels = {"fake": self}
        self.sent = []
        self.stopped = asyncio.Event()
        self.delivered = asyncio.Event()

    async def _start_channel(self, name, channel):
        await self.stopped.wait()

    def get_channel(self, name):
        return self

    async def send(self, msg):
        self.sent.append(msg.content)
        self.delivered.set()

    async def stop_all(self):
        self.stopped.set()


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["disable", "delete", "password", "demote", "transfer",
                                  "recreate", "queued", "running", "outbound", "restart"])
async def test_realtime(mu_isolated_root, monkeypatch, case):
    revocation.initialize()
    identity.save_user("admin", "fixture")
    uid = identity.save_user("alice", "fixture", preset="learner")["id"]
    bob = identity.save_user("bob", "fixture", preset="learner")["id"]
    if case == "demote":
        identity.set_role("alice", "admin")
    monkeypatch.setenv("DEEPTUTOR_CAMPUS", "1")
    actor = job_identity(uid)
    manager = PartnerManager()
    channel = FakeChannel()
    monkeypatch.setattr(PartnerManager, "_build_channel_manager", lambda *a, **kw: channel)
    config = PartnerConfig(name="p", owner_id=uid)
    with user_context(actor):
        manager.authorize_owner("p", config)
    entered = asyncio.Event()
    cancelled = asyncio.Event()
    calls = []

    async def turn(self, msg, **kwargs):
        assert active_user() == checkpoint().actor == actor
        calls.append(msg.content)
        entered.set()
        if case == "running":
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()
        return "reply", [], []

    monkeypatch.setattr(PartnerRunner, "_run_turn", turn)
    if case == "restart":
        manager = PartnerManager()
        await manager.auto_start_partners()
        assert manager.get_partner("p").running
    instance = await manager.start_partner("p")
    bus = instance.runner.bus
    if case == "outbound":
        consume = bus.consume_outbound
        queued = asyncio.Event()
        release = asyncio.Event()

        async def paused():
            result = await consume()
            queued.set()
            await release.wait()
            return result

        monkeypatch.setattr(bus, "consume_outbound", paused)
    msg = InboundMessage("fake", "sender", "room", "hello")
    try:
        await bus.publish_inbound(msg)
        if case != "queued":
            await asyncio.wait_for(entered.wait(), 4)
            if case not in ("running", "outbound"):
                await asyncio.wait_for(channel.delivered.wait(), 4)
                assert channel.sent == ["reply"]
        if case == "outbound":
            await asyncio.wait_for(queued.wait(), 4)
        if case == "transfer":
            manager.save_config("p", replace(config, owner_id=bob,
                                             owner_generation=job_identity(bob).generation))
            assert not manager.load_config("p").owner_generation
        elif case in ("delete", "recreate"):
            identity.delete_user("alice")
            if case == "recreate":
                assert identity.save_user("alice", "new")["id"] != uid
        elif case == "password":
            identity.set_password("alice", "new")
        elif case == "demote":
            identity.set_role("alice", "user")
        else:
            identity.set_disabled("alice", True)
        if case == "outbound":
            release.set()
            await asyncio.sleep(0)
        with pytest.raises(PermissionError):
            await bus.publish_inbound(msg)
        await asyncio.wait_for(channel.stopped.wait(), 5)
        assert not manager.get_partner("p")
        if case == "queued":
            assert not calls
        if case == "running":
            assert cancelled.is_set()
        if case in ("queued", "running", "outbound"):
            assert not channel.sent
        fresh = PartnerManager()
        # Simulate an unclean shutdown that retained the previous auto-start intent.
        fresh.save_config("p", fresh.load_config("p"), auto_start=True)
        await fresh.auto_start_partners()
        assert not fresh.get_partner("p")
        with pytest.raises(PermissionError):
            await fresh.start_partner("p")
        if case == "password":
            with user_context(job_identity(bob)), pytest.raises(PermissionError):
                fresh.authorize_owner("p", fresh.load_config("p"))
            with user_context(job_identity(uid)):
                fresh.authorize_owner("p", fresh.load_config("p"))
            await fresh.start_partner("p")
            await fresh.stop_partner("p")
    finally:
        await manager.stop_all()
