"""Shared synthetic, workspace-isolated course."""
from uuid import uuid4
import pytest
from deeptutor.services.cn_study import course_files, sources, live_study

from deeptutor.services.cn_study.store import DoubtStore


@pytest.fixture
def flow(tmp_path,monkeypatch):
    root=tmp_path/"kb"
    (root/"raw").mkdir(parents=True)
    monkeypatch.setattr(course_files,"destination",lambda _:("kb",root/"raw"))
    monkeypatch.setattr(sources,"_directory",lambda _:root)
    store=DoubtStore(tmp_path,"student","v1","workspace")
    cid=store.course_change("",0,"create",dict(course="测试",term="冬季"))

    def upload(text,name="讲义.md"):
        return course_files.upload(store,cid,store.catalog()[0]["revision"],name,text.encode())

    def act(action,**changes):
        prev=live_study.latest(store,cid) or {}
        return live_study.command(store,cid,dict(action=action,request_id=uuid4().hex,minutes=15,
                                id=prev.get("id",""),revision=prev.get("revision",0))|changes)

    def ask(q,follow=False,**kw):
        reply=act("ask",question=q,follow_up=follow,**kw)
        for _ in range(5):
            if reply["state"]=="running":
                reply=act("advance")
        return reply
    act.upload,act.ask,act.store,act.cid=upload,ask,store,cid
    return act
