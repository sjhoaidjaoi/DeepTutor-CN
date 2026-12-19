"""New material, questions and cross-course permissions, with no external calls."""
import asyncio
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

import pymupdf
import pytest

from deeptutor.services.cn_study import course_files as files, live_study as live, sources, training
from deeptutor.services.cn_study.store import DoubtStore, RevisionConflict


@pytest.fixture
def course(tmp_path, monkeypatch):
    store = DoubtStore(tmp_path, "student", "one", "main")
    cid = store.course_change("", 0, "create", dict(course="经济学", term="秋"))
    root = tmp_path / "kb"
    (root/"raw").mkdir(parents=True)
    monkeypatch.setattr(files, "destination", lambda cid: ("notes", root/"raw"))
    monkeypatch.setattr(sources, "_directory", lambda key: root)
    def upload(text, name="课堂.md", rev=1):
        return files.upload(store, cid, rev, name, text.encode() if isinstance(text, str) else text)
    def send(action, **extra):
        prev = live.latest(store, cid) or {}
        return live.command(store, cid, dict(action=action, id=prev.get("id",""),
                    revision=prev.get("revision",0),request_id=uuid4().hex, **extra))
    send.upload, send.cid, send.store, send.root = upload, cid, store, root
    return send


TEXT = "需求定理指出，在其他条件相同时，价格上涨会使需求量下降。\n供给曲线反映生产者的出售意愿。"
QUESTION = "为什么商品涨价时买的人变少了？"


def ask(course, text=QUESTION, minutes=12):
    result = course("ask", question=text, minutes=minutes)
    for _ in range(6):
        if result["state"] != "running":
            return result
        result = course("advance")
    pytest.fail("Flow did not terminate")


def test_course_lifecycle(course):
    result = course.upload(TEXT)
    assert result["pages"] == 1
    assert course.upload(TEXT, rev=2)["added"] == 0
    ready = ask(course)
    assert ready["state"] == "ready" and "需求量" in ready["quote"]
    assert "answer" not in ready and sum(x["minutes"] for x in ready["plan"]) == 12
    assert len(ready["log"]) == 5
    active = course("practice")
    assert "lesson" not in active and "quote" not in active and "answer" not in active
    done = course("submit", answer="错误")
    assert done["correct"] is False and done["answer"] in done["quote"]
    assert done["plan"] != ready["plan"] and training.progress(course.store, course.cid)["answered"] == 0
    assert ask(course, "三角函数如何求导？")["state"] == "missing"


@pytest.mark.parametrize("name", ["../outside.md", "x.exe", "x.doc", "a:b.md", "a.php.txt/../bad.txt"])
def test_unsafe_file(course, name):
    with pytest.raises(ValueError):
        course.upload(TEXT,name)
    assert not course.store.catalog()[0]["links"]


def test_pdf_automatic_pages_and_revocation(course):
    with pymupdf.open() as pdf:
        pdf.new_page()
        pdf.new_page().insert_text((10,30),"边际成本是每多生产一件产品增加的成本。",fontname="china-s")
        added = course.upload(pdf.tobytes(),"教材.pdf")
    assert added["added"] == 1
    task = ask(course,"什么叫边际成本？")
    assert task["page"] == 2
    course.store.course_change(course.cid,2,"unlink",dict(link_id=task["ref"]))
    returned = live.latest(course.store,course.cid)
    assert "quote" not in returned and "lesson" not in returned
    with pytest.raises(LookupError):
        live.latest(DoubtStore(course.store.path.parent,"other","one","main"),course.cid)


def test_web_budget_boundaries(tmp_path):
    from scripts.cn_study_web import WebBudget, WebClient, CASES
    from scripts.cn_study_pilot import Stop
    budget = WebBudget(tmp_path)
    for kind,n in (("embedding",8),("llm",12)):
        for _ in range(n):
            ticket=budget.reserve(kind)
            budget.finish(ticket,2500,0 if kind=="embedding" else 1000)
        with pytest.raises(Stop):
            WebBudget(tmp_path).reserve(kind)
    assert budget.summary()["reserved_micro"]==202000
    for _,q,text in CASES:
        assert WebClient.allows(q,text.splitlines())
        assert not WebClient.allows(q,[text,"我的隐私"])
        assert not WebClient.allows(q+"隐私",text.splitlines())
    other=WebClient(tmp_path, "llm-test", "unused")
    with pytest.raises(Stop):
        asyncio.run(other.embed(["自己的课程资料"]))
    with pytest.raises(Stop):
        asyncio.run(other.ask("教学员","",dict(问题=q,原文="私人课程")))
    with pytest.raises(Stop):
        asyncio.run(other.ask("教学员","",dict(问题=q,原文=text.splitlines()[1],其他="秘密")))


@pytest.mark.parametrize("fault",["none","bad_term","timeout","veto"])
def test_roles_and_recovery(course,monkeypatch,fault):
    from scripts.cn_study_web import CASES, WebClient
    from deeptutor.services.cn_study import lesson_agents as agents
    name,q,material = CASES[0]
    calls=[]
    class Model:
        allows=staticmethod(WebClient.allows)
        async def embed(self,rows):
            calls.append("embed")
            if fault=="timeout":
                raise TimeoutError
            return [[int(i==k) for i in range(1024)] for k in ([0,1,2] if len(rows)==3 else [1])]
        async def ask(self,role,prompt,inputs):
            calls.append(role)
            assert set(inputs)<={"问题","原文","讲解","题目"}
            return dict(lesson="无内容时不删除元素，返回空标记。",answer="空标记",
                        term="错误词" if fault=="bad_term" else "空标记",ok=fault!="veto")
    monkeypatch.setattr(agents,"provider",Model())
    course.upload(material)
    result=ask(course,q)
    assert result["state"]=="ready" and result["goal"]=="stack"
    assert result["model"]==(fault=="none")
    assert result["fallback"]==(fault!="none")
    if fault=="timeout":
        assert calls==["embed"]
    if fault=="none":
        assert calls==["embed","embed","教学员","练习员","核验员"]
    course("practice")
    course("submit",answer="空标记")
    previous=list(calls)
    assert ask(course,"请讲解空栈")["model"] is False and calls==previous


def test_untrusted_params_and_duplicate_advance(course):
    course.upload(TEXT)
    created=course("ask",question=QUESTION,minutes=5)
    cmd=dict(id=created["id"],revision=1,request_id=uuid4().hex,action="advance")
    first=live.command(course.store,course.cid,cmd)
    assert first==live.command(course.store,course.cid,cmd)
    with pytest.raises(RevisionConflict):
        live.command(course.store,course.cid,cmd|dict(action="cancel"))
    with pytest.raises(RevisionConflict):
        live.command(course.store,course.cid,cmd|dict(request_id=uuid4().hex))
    assert course("cancel")["state"]=="cancelled"


def test_retest_hidden_and_delayed(course,monkeypatch):
    from deeptutor.services.cn_study import evidence
    from time import time_ns
    now=time_ns()//1_000_000
    def train(action,**kwargs):
        return training.run(course.store,course.cid,dict(action=action,goal="stack",minutes=15,
            focus=[],exclude=[],locked=[],request_id=uuid4().hex,**kwargs),now=now)
    active=train("start",condition="pop")["active"]
    train("submit",attempt_id=active["id"],answer="8,EMPTY")
    now+=2*evidence.DAY
    monkeypatch.setattr(live,"time_ns",lambda:now*1_000_000)
    course.upload("栈满时入栈操作无法再添加元素，保持原栈顶不变。")
    ready=ask(course,"栈满时可以继续入栈吗？")
    assert ready["goal"]=="stack"
    row=train("start",condition="full")["active"]
    assert row["role"]=="lesson"
    assert live.latest(course.store,course.cid)["state"]=="masked"
    with pytest.raises(RevisionConflict):
        course("practice")


@pytest.mark.parametrize("data,name", [(b"","empty.txt"), (b"not a pdf","a.pdf"),(b"invalid","a.pptx"),
    (b"x"*(12*1024*1024+1),"big.md"),(b"x\x00abc","x.txt")])
def test_reject_malformed_upload(course,data,name):
    with pytest.raises(ValueError):
        course.upload(data,name)
    assert not course.store.catalog()[0]["links"]


def test_http_upload_and_quiz(course,monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from deeptutor.api.routers import practice
    monkeypatch.setattr(practice,"_doubts",lambda response:course.store)
    app=FastAPI()
    app.include_router(practice.router)
    path="/cn/v1/courses/"+course.cid
    with TestClient(app) as client:
        r=client.post(path+"/materials?revision=1",files={"file":("a.md",TEXT.encode())})
        assert r.status_code==200 and r.json()["added"]==1
        invalid=client.post(path+"/lesson",json=dict(action="ask",request_id=uuid4().hex,
                            question=QUESTION,model="not_allowed"))
        assert invalid.status_code==422
        task=client.post(path+"/lesson",json=dict(action="ask",request_id=uuid4().hex,question=QUESTION))
        assert task.status_code==200 and task.json()["state"]=="running"
        assert client.get(path+"/lesson").json()==task.json()


@pytest.mark.parametrize("kind", [".docx", ".pptx"])
def test_office_automatic_text(course, kind):
    from zipfile import ZipFile
    data = BytesIO()
    xml = '<doc xmlns:w="urn:w"><w:p><w:t>{}</w:t></w:p></doc>'
    with ZipFile(data, "w") as z:
        if kind == ".docx":
            z.writestr("word/document.xml", xml.format(" " * 3000 + TEXT))
        else:
            z.writestr("ppt/presentation.xml",
                       '<p xmlns:r="urn:r"><sldIdLst><sldId r:id="B"/><sldId r:id="A"/></sldIdLst></p>')
            z.writestr("ppt/_rels/presentation.xml.rels",
                       '<rels><r Type="ppt/slide" Id="A" Target="slides/slide1.xml"/>'
                       '<r Type="ppt/slide" Id="B" Target="slides/slide2.xml"/></rels>')
            z.writestr("ppt/slides/slide1.xml", xml.format(TEXT))
            z.writestr("ppt/slides/slide2.xml", xml.format("第一讲"))
    course.upload(data.getvalue(), "课堂" + kind)
    task = ask(course)
    assert task["state"] == "ready" and task["page"] == 2
    assert "需求量" in task["quote"]


def test_failed_claim_resumes_locally_and_ignores_duplicate_worker(course, monkeypatch):
    course.upload(TEXT)
    course("ask", question=QUESTION, minutes=3)
    run = live.agents.work

    async def interrupted(*args):
        with pytest.raises(RevisionConflict, match="BUSY"):
            course("advance")
        raise RuntimeError("simulated interrupted worker")

    monkeypatch.setattr(live.agents, "work", interrupted)
    with pytest.raises(RuntimeError, match="interrupted"):
        course("advance")
    monkeypatch.setattr(live.agents, "work", run)
    for _ in range(5):
        result = course("advance")
    assert result["state"] == "ready" and result["fallback"]
    assert [item["minutes"] for item in result["plan"]] == [1, 1, 1]
    assert course("practice")["state"] == "answer"
    checked = course("submit", answer=live.agents.cloze(result["quote"]))
    assert checked["correct"] is True and sum(s["minutes"] for s in checked["plan"]) == 3


def test_ambiguous_blank_is_not_a_question(course):
    course.upload("需求量下降时，价格____。")
    assert ask(course)["state"] == "missing"


def test_upload_is_version_and_owner_scoped(course, tmp_path):
    with pytest.raises(ValueError):
        course.upload(TEXT, "a"*121+".txt")
    course.upload(TEXT)
    with pytest.raises(RevisionConflict):
        course.upload("重放旧版本。", "other.txt")
    other = DoubtStore(tmp_path, "someone", "one", "main")
    with pytest.raises(LookupError):
        files.upload(other, course.cid, 2, "x.txt", TEXT.encode())
    with pytest.raises(LookupError):
        live.latest(other, course.cid)
    assert len(list((course.root / "raw").iterdir())) == 1


def test_revoked_completed_quiz_can_be_dismissed(course):
    course.upload(TEXT)
    ready = ask(course)
    course("practice")
    assert course("submit", answer="错误")["state"] == "done"
    course.store.course_change(course.cid, 2, "unlink", dict(link_id=ready["ref"]))
    assert live.latest(course.store, course.cid)["state"] == "revoked"
    assert course("cancel")["state"] == "cancelled"
    assert ask(course)["state"] == "missing"


def test_only_question_words_in_common_are_not_evidence(course):
    course.upload("函数的导数是什么？\n导数表示函数的瞬时变化率。")
    assert ask(course, "水星的大气成分是什么？")["state"] == "missing"


def test_local_definition_explains_actual_direction(course):
    course.upload(TEXT)
    task = ask(course)
    assert "价格上涨" in task["lesson"] and "需求量下降" in task["lesson"]


@pytest.mark.parametrize(("question", "intent"), [
    ("空栈弹出时怎样处理？", "方法"), ("机会成本如何定义？", "概念"),
    ("什么叫机会成本？", "概念"), ("为什么栈是后进先出？", "原因")
])
def test_plan_is_specific_to_intent_and_text(course, question, intent):
    course.upload("空栈弹出时返回空标记，栈内元素数量保持为零。\n"
                  "机会成本是放弃的其他方案中的最高收益。\n栈是后进先出的线性结构。")
    ready = ask(course, question)
    assert ready["intent"] == intent
    assert live.agents.cloze(ready["quote"]) in ready["plan"][1]["title"]
    assert "plan" not in course("practice")
