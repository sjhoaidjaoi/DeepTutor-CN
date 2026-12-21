"""07-A/B/C invariants tested against real temporary databases."""
from types import SimpleNamespace
from uuid import uuid4
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
import pytest

from deeptutor.api.routers import community, practice, student
from deeptutor.services.cn_study.community import Action, Community, CommunityError, local_origin

ORIGIN = "http://127.0.0.1:19054"


def write(user, op, **data):
    with user.transaction(write=True) as s:
        return s.write(Action(op=op, **data)).get("id")


def read(user, view="all", target="", **kw):
    with user.transaction() as s:
        return s.read(view, target, **kw)


def post(user, kind="question", body="求导的依据", **kw):
    return write(user, "publish", kind=kind, body=body, title="讨论", confirm=True,
                 **({"nonce": uuid4().hex} | kw))


def reply(user, target, parent=""):
    return write(user, "reply", target=target, parent=parent, body="用导数定义", nonce=uuid4().hex)


@pytest.fixture
def pair(tmp_path):
    return Community(tmp_path, "private-one", True), Community(tmp_path, "private-two")


def test_identity_visibility_and_profile(pair):
    a,b=pair
    member=read(a)["me"]
    write(a,"profile",nickname="松果",revision=member["revision"],bio="一名同学")
    with pytest.raises(CommunityError):
        write(a,"profile",nickname="旧资料",revision=1)
    uid=member["id"]
    assert read(b,"profile",uid)["profile"]["nickname"]=="松果"
    assert "private-" not in json.dumps(read(b,"profile",uid))
    assert read(Community(a.path.parent,"new-generation"))["me"]["id"]!=uid
    write(b,"follow",target=uid,enabled=True)
    write(b,"follow",target=uid,enabled=True)
    assert read(a,"profile")["stats"]["followers"]==1
    assert read(a)["unread"]==1
    write(b,"seen")
    assert read(a)["unread"]==1
    write(a,"seen")
    assert not read(a)["unread"]


def test_acceptance_requires_owner_correct_thread_and_answer(pair):
    a,b=pair
    key=post(a)
    other=post(a)
    assert len(read(b,"waiting")["posts"])==2
    answer=reply(b,key)
    discussion=reply(a,key,answer)
    assert len(read(b,"waiting")["posts"])==1
    assert read(a,"thread",key)["posts"][1]["reply_to"]==read(b)["me"]["nickname"]
    for user, thread, item in [(a,other,answer),(b,key,answer),(a,key,discussion)]:
        with pytest.raises(CommunityError):
            write(user,"accept",target=thread,parent=item,revision=1,enabled=True)
    with pytest.raises(CommunityError):
        reply(b,other,answer)
    write(a,"accept",target=key,parent=answer,revision=1,enabled=True)
    assert read(a,"thread",key)["post"]["accepted"]==answer
    assert read(b,"notifications")["events"][0]["event"]=="accept"
    write(a,"accept",target=key,parent=answer,revision=2,enabled=False)
    assert not read(a,"thread",key)["post"]["accepted"]
    write(a,"accept",target=key,parent=answer,revision=3,enabled=True)
    write(b,"remove",target=answer,revision=1)
    assert not read(a,"thread",key)["post"]["accepted"]


def test_idempotent_marks_private_saves_and_withdrawal(pair):
    a,b=pair
    nonce=uuid4().hex
    key=post(a,"note",nonce=nonce)
    assert post(a,"note",nonce=nonce)==key
    reply(b,key)
    for _ in range(2):
        for op in ("save","helpful"):
            write(b,op,target=key,enabled=True)
    assert read(a)["posts"][0]["votes"]==1
    assert not read(a,"saved")["posts"] and read(b,"saved")["posts"]
    with pytest.raises(CommunityError):
        write(b,"remove",target=key,revision=1)
    with pytest.raises(CommunityError):
        write(b,"edit",target=key,title="x",body="y",confirm=True,revision=1)
    write(a,"edit",target=key,title="修改",body="x",confirm=True,revision=1)
    with pytest.raises(CommunityError):
        write(a,"remove",target=key,revision=1)
    write(a,"remove",target=key,revision=2)
    assert post(a,"note",nonce=nonce)==key
    assert not read(b,"saved")["posts"] and not read(a)["posts"]
    assert not read(a,"notifications")["events"]
    with pytest.raises(CommunityError):
        read(b,"thread",key)


def test_blocks_remove_access_in_both_directions(pair):
    a,b=pair
    root=post(a)
    item=post(b)
    uid=read(a)["me"]["id"]
    write(b,"follow",target=uid,enabled=True)
    write(b,"save",target=root,enabled=True)
    write(b,"block",target=uid,enabled=True)
    assert not read(b,"saved")["posts"]
    assert not read(a)["unread"]
    assert read(b,"blocks")["blocks"][0]["id"]==uid
    for actor,key in ((a,item),(b,root)):
        with pytest.raises(CommunityError):
            read(actor,"thread",key)
        with pytest.raises(CommunityError):
            reply(actor,key)
    write(b,"block",target=uid,enabled=False)
    assert read(b,"thread",root)["post"]["id"]==root
    assert not read(b,"following")["posts"]


def test_moderation_is_admin_only(pair):
    admin,user=pair
    item=post(admin,"experience")
    write(user,"report",target=item,body="有个人信息")
    with pytest.raises(CommunityError):
        read(user,"moderation")
    flag=read(admin,"moderation")["flags"][0]
    assert "actor" not in flag
    with pytest.raises(CommunityError):
        write(user,"moderate",target=flag["id"],enabled=True)
    write(admin,"moderate",target=flag["id"],enabled=True)
    assert not read(user)["posts"] and not read(admin,"moderation")["flags"]


def test_search_pagination_and_rate_limit(pair):
    a,b=pair
    for i in range(25):
        post(a,"experience",tags="单词",course="英语",body="Task"+str(i))
    with pytest.raises(CommunityError) as exc:
        post(a)
    assert exc.value.status==429
    assert read(b,q="英语",kind="experience")["more"]
    assert len(read(b,q="单词",page=2)["posts"])==1
    assert len(read(b,q="task23")["posts"])==1
    assert not read(b,q="%' OR 1=1;--")["posts"]


@pytest.mark.parametrize("changes", [
    {"confirm": False}, {"body":"  "}, {"body":"![test](asset/private)"},
    {"body":"data:image/png;base64,hello"}, {"author":"other"}, {"admin":True}, {"note_id":"id"},
])
def test_disallow_implicit_publish_and_nonpublic_fields(changes):
    with pytest.raises(ValidationError):
        Action.model_validate(dict(op="publish",title="t",body="x",confirm=True,nonce=uuid4().hex)|changes)


def test_api_is_opt_in_session_bound_and_stale_tabs_retire(tmp_path,monkeypatch):
    root=SimpleNamespace(get_user_root=lambda:tmp_path,workspace_root=tmp_path)
    user=SimpleNamespace(id="alice",role="user",generation=1,session_id="abc",check_session=lambda:None)
    for module in (practice,student,community):
        if module is not community:
            monkeypatch.setattr(module,"get_path_service",lambda:root)
        monkeypatch.setattr(module,"get_current_user",lambda:user)
    monkeypatch.setattr(community,"get_runtime_data_root",lambda:tmp_path)
    monkeypatch.setenv("DEEPTUTOR_CN_STUDY","1")
    monkeypatch.setenv("DEEPTUTOR_CN_COMMUNITY_ORIGIN","https://example.com")
    assert not local_origin()
    monkeypatch.setattr(practice,"campus",lambda:False)
    monkeypatch.setattr(community.auth,"AUTH_ENABLED",True)
    monkeypatch.setattr(community.auth,"POCKETBASE_ENABLED",False)
    app=FastAPI()
    app.include_router(practice.router)
    with TestClient(app,base_url="http://testserver/cn/v1/student/") as client:
        client.headers["X-Student-Identity"]=client.get("desk").json()["identity"]
        assert client.get("community").status_code==404
        monkeypatch.setenv("DEEPTUTOR_CN_COMMUNITY_ORIGIN",ORIGIN)
        data=client.get("community")
        assert data.status_code==200 and "no-store" in data.headers["cache-control"]
        assert client.post("community",json={"op":"seen"}).status_code==403
        client.headers["Origin"]=ORIGIN
        assert client.post("community",json={"op":"seen"}).status_code==200
        assert client.get("community?view=moderation").status_code==403
        user.session_id=""
        assert client.get("community").status_code==401
        user.session_id="changed"
        user.generation=2
        assert client.get("community").status_code==412
        assert client.post("community",json={"op":"seen"}).status_code==412
        del client.headers["X-Student-Identity"]
        assert client.get("community").json()["me"]["id"]!=data.json()["me"]["id"]
        assert client.post("community",json={"op":"seen"}).status_code==412

def test_publication_crosses_only_the_private_store_boundary(tmp_path,monkeypatch):
    """A private PathService must never be used as the discussion root."""
    from starlette.requests import Request

    monkeypatch.setenv("DEEPTUTOR_CN_STUDY", "1")
    monkeypatch.setenv("DEEPTUTOR_CN_COMMUNITY_ORIGIN", ORIGIN)
    monkeypatch.setattr(community.auth,"AUTH_ENABLED",True)
    monkeypatch.setattr(community.auth,"POCKETBASE_ENABLED",False)
    monkeypatch.setattr(community,"get_runtime_data_root",lambda:tmp_path)
    request=Request({"type":"http","headers":[(b"origin",ORIGIN.encode())]})

    def as_member(name):
        user=SimpleNamespace(id=name,role="user",session_id="test")
        monkeypatch.setattr(community,"get_current_user",lambda:user)
        private = tmp_path / "users" / name
        return student.StudentStore(private,name,1,"")

    alice=as_member("alice")
    alice.save("notes",0,{"text":"我的私密原文"})
    with community.member_session(request,alice,True) as s:
        key=s.write(Action(op="publish",kind="note",title="公开标题",body="摘选",
                           nonce=uuid4().hex,confirm=True))["id"]
    bob=as_member("bob")
    with community.member_session(request,bob) as s:
        detail=s.read("thread",key)
        assert detail["post"]["body"]=="摘选"
        assert "我的私密原文" not in json.dumps(detail,ensure_ascii=False)
        assert detail["post"]["author"]["id"]!=detail["me"]["id"]
    assert bob.read()=={}
    assert alice.read()["notes"]["data"]["text"]=="我的私密原文"


@pytest.mark.asyncio
async def test_registration_remains_invite_only_outside_local_group(tmp_path,monkeypatch):
    from fastapi import HTTPException, Request, Response
    from deeptutor.api.routers import auth as gate
    from deeptutor.multi_user import identity

    monkeypatch.setattr(identity, "USERS_FILE",tmp_path/"users.json")
    monkeypatch.setattr(gate,"campus",lambda:False)
    monkeypatch.setattr(gate,"AUTH_ENABLED",True)
    monkeypatch.setattr(gate,"POCKETBASE_ENABLED",False)
    monkeypatch.setattr(gate,"PRIVATE_LOGIN_HOSTS",())
    monkeypatch.setattr(gate,"is_first_user",lambda:False)
    monkeypatch.setenv("DEEPTUTOR_CN_STUDY","1")
    monkeypatch.delenv("DEEPTUTOR_CN_COMMUNITY_ORIGIN",raising=False)
    req=Request({"type":"http","headers":[]})
    form=gate.RegisterRequest(username="learner",password=uuid4().hex)
    for mode in ("default","missing-origin","campus"):
        if mode!="default":
            monkeypatch.setenv("DEEPTUTOR_CN_COMMUNITY_ORIGIN",ORIGIN)
        if mode=="campus":
            monkeypatch.setattr(gate,"campus",lambda:True)
            req=Request({"type":"http","headers":[(b"origin",ORIGIN.encode())]})
        with pytest.raises(HTTPException) as exc:
            await gate.register(form,req,Response())
        assert exc.value.status_code==403

def test_only_actual_answers_leave_waiting_and_stats_stay_consistent(pair):
    a,b=pair
    key=post(a)
    reply(a,key)
    assert read(b,"waiting")["posts"][0]["id"]==key
    answer=reply(b,key)
    assert not read(a,"waiting")["posts"]
    author=read(b)["me"]["id"]
    assert read(a,"answers",author)["stats"]==read(a,"profile",author)["stats"]
    write(a,"accept",target=key,parent=answer,enabled=True,revision=1)
    write(a,"accept",target=key,parent=answer,enabled=False,revision=2)
    assert not read(b,"notifications")["events"]
    for state in (True,False):
        write(a,"helpful",target=answer,enabled=state)
        write(a,"follow",target=author,enabled=state)
    assert not read(b,"notifications")["events"]
    assert read(a,"profile",author)["stats"]["followers"]==0
