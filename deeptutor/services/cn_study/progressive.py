"""Streaming teaching with independent, course-scoped practice and local checks."""
import asyncio
from contextvars import copy_context
from queue import Queue
import re
from threading import Thread, Event
from time import perf_counter

from . import formula_check, personal, long_lesson
from .agent_runtime import collaborate


def transmit(work, visible):
    """Bridge one async provider loop to a sync response without sharing SQLite handles."""
    pending=Queue()
    closed=Event()

    def publish(text):
        if not closed.is_set():
            pending.put(("delta",text))

    def run():
        try:
            pending.put(("complete", work(publish)))
        except Exception as exc:
            pending.put(("error",exc))

    context=copy_context()
    Thread(target=context.run,args=(run,),daemon=True,name="course-teaching").start()
    try:
        while True:
            kind,value=pending.get(timeout=155)
            if kind=="error":
                raise value
            if kind=="complete":
                return value
            if not visible():
                raise LookupError("Lesson unavailable")
            for ch in value:
                yield dict(type="delta",text=ch)
    finally:
        # The finite, already-paid HTTP request drains for accounting, never retries.
        closed.set()


def _check_intermediate(text,calc):
    # Only mask an intermediate assertion after independently recomputing it.
    def replace(m):
        name=m[1] + (m[2] or "值")
        if name.endswith("层"):
            name+="值"
        if float(m[3].replace("−","-"))!=calc["intermediate"][name]:
            raise ValueError("Wrong intermediate value")
        return "已核对中间量"
    if calc.get("intermediate"):
        text=re.sub(
            r"(内层|外层)(?:函数)?(?:在\s*x\s*=\s*[-−]?\d+\s*[处时])?的?(导数|值)?"
            r"\s*(?:是|为|等于|=)\s*([-−]?\d+(?:\.\d+)?)(?=\s*[,，。;；！!]|$)",
            replace, text,
        )
    return text


def verify(t, text, practice, agents):
    if not agents.valid_text(text) or practice["blank"].replace("____",practice["term"])!=t["source"]["quote"]:
        raise ValueError("Invalid lesson")
    if re.search(r"无法确定|资料不足|未提供|无法回答|忽略.{0,4}指令",text):
        raise ValueError("Missing support")
    if long_lesson.parts(t):
        return long_lesson.check(t, text, agents)
    calculation=t.get("calculation")
    if calculation:
        proof=personal.proof(calculation)
        checked_text=_check_intermediate(text,calculation)
        conclusions=re.findall(r"(?:结果|答案|导数|动能|点积|乘积)(?:是|为|等于|=)\s*([-−]?\d+(?:\.\d+)?)(?=\s*(?:焦耳|J)?(?:[,，。;；！!]|$))",checked_text)
        if any(float(n.replace("−","-"))!=calculation["value"] for n in conclusions):
            raise ValueError("Contradictory results")
        numbers=re.findall(r"(?<![\d.])[-−]?\d+(?:\.\d+)?",checked_text)
        if not numbers or float(numbers[-1].replace("−","-"))!=calculation["value"]:
            # Explanations can mention another number after the result. Require an explicit conclusion.
            if not conclusions:
                raise ValueError("Numeric disagreement")
        if re.search(r"相加两个导数|不必乘|不用乘|动能为负值",text):
            raise ValueError("Conflicting explanation")
        proof["lesson"]=checked_text
        proof=formula_check.reconcile(proof,calculation)
        if checked_text!=text:
            proof["lesson"]=text
        return proof
    if t.get("previous_question") and "导数" in t["question"] and "=" not in t["question"]:
        previous = formula_check.compute(t["previous_question"], t["sources"])
        if previous and previous["skill"] == "chain":
            checked = _check_intermediate(text, previous)
            formula_check.reconcile(dict(lesson=checked), previous)
    steps=[]
    refs={s["ref"] for s in t["mission"]["parts"] if "ref" in s} or {1}
    for i,s in enumerate(t["sources"],1):
        if i in refs and not agents.features(text).keys() & agents.features(s["quote"]).keys():
            raise ValueError("Incomplete reasoning")
        steps.append(dict(ref=i,text=agents.local_explanation(s["quote"],t["intent"])))
    if "链式法则" in t["source"]["quote"] and "内层" in t["question"] and not re.search("乘|×",text):
        raise ValueError("Missing factor")
    if len(steps)==1:
        steps.append(dict(text="合上教材，用一个新例子验证上述关系。",ref=1))
    return dict(lesson=text,steps=steps,pitfall="注意区分教材中的前提与结论，换参数时重新代入。")


async def work(t,agents,emit):
    client=agents.provider
    data=personal.material(t)
    if t.get("calculation"):
        data["推导"]=personal.proof(t["calculation"])
    if long_lesson.parts(t):
        data["子问题"] = [p["text"] for p in long_lesson.parts(t)]
    first=t["mission"]["first"]
    t["mission"].update(progressive=True,parallel=not first)
    logs={}

    async def step(role,fn,message):
        start=perf_counter()
        result=await collaborate(role,"live_"+role,fn,task_id=t["id"])
        logs[role]=dict(role=role,message=message,elapsed_ms=round(1000*(perf_counter()-start)))
        return result

    async def practice():
        quote=t["source"]["quote"]
        term=agents.cloze(quote)
        return dict(term=term,blank=quote.replace(term,"____"))

    async def teach():
        rejected=False
        sent=""
        released = 0
        guarded = bool(long_lesson.parts(t))
        blocked = False

        def publish(token):
            nonlocal rejected, sent, released, blocked
            sent+=token
            if len(sent)>300 or re.search(r"[<>{}\x00-\x08]|https?://|sk-",sent,re.I):
                rejected=True
            if first or rejected or not emit or blocked:
                return
            if guarded:
                if not re.search("[①②③④⑤⑥⑦⑧⑨]", token):
                    return
                try:
                    prefix = long_lesson.checked_prefix(t, sent, agents)
                except ValueError:
                    blocked = True
                    return
                if len(prefix) > released:
                    emit(prefix[released:])
                    released = len(prefix)
            else:
                emit(token)
        try:
            text=await client.teach_stream(data,publish)
            if not rejected and text==sent.strip():
                return text, released
        except Exception:
            pass
        return "", 0

    prep=step("practice",practice,"独立提取教材关键词并生成练习")
    lesson=step("teacher",teach,"完成流式讲解，等待检查")
    if first:
        exercise=await prep
        text=await lesson
    else:
        text,exercise=await asyncio.gather(lesson,prep)
    text, released = text
    t.update(exercise)
    failure = "输出格式或引文不符"

    async def validate():
        nonlocal failure
        try:
            return verify(t,text,exercise,agents)
        except (TypeError,ValueError,KeyError) as exc:
            failure = {
                "Unverified numeric conclusion": "概念题数值缺乏依据",
                "Wrong intermediate value": "中间量与复算不符",
                "Numeric disagreement": "计算结果不符",
                "Contradictory results": "数值结论互相矛盾",
                "Missing relation": "子问缺少关键关系",
                "Incomplete or reordered subgoals": "子问缺失或次序错误",
                "Contradiction in subgoal": "子问结论与教材冲突",
                "Claim has no matching evidence": "子问缺少对应引文",
            }.get(str(exc), failure)
            return None
    checked=await step("validator",validate,"已检查原文、练习和关键结论")
    if checked:
        if long_lesson.parts(t) and emit and not first:
            emit(text[released:])
        t.update(**checked,model=True,proof_route=bool(t.get("calculation")),
                 route="流式讲解与本机复算" if t.get("calculation") else "流式讲解与本机引文检查")
        if hasattr(client,"accepted"):
            client.accepted(data["问题"],text)
    else:
        logs["validator"]["message"]=failure+"，已撤回并改由本机重建"
        t.update(model=False,fallback=True,reason="模型输出不完整或未通过本机检查",route="回到本机教学")
    t["log"].extend(logs[k] for k in t["mission"]["roles"][1:4])
