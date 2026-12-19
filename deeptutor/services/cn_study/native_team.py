"""Course-scoped execution through upstream capabilities, with a metered model transport."""
import asyncio
import json
import re
from time import perf_counter
from contextlib import suppress
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4

from deeptutor.core.context import UnifiedContext
from deeptutor.core.stream import StreamEventType
from deeptutor.runtime.stream_bus import StreamBus
from deeptutor.runtime.registry.tool_registry import ToolRegistry
from . import pilot

PROMPTS = {
    "solve": "深度解题。仅解资料支持的数值题，分步给出关键代入量、推导和独立复核，数学用普通文本，说明一个常见错误。最后以最终结果为N结束，N写具体数字。限150字。",
    "code": "编程助教。只评审给定 Python 片段，不执行。用第N行标明行号，指出问题、正确运算符，给出零、负数等边界测试。限100字。",
    "FINISH": "作为研究员，提取所给材料中的关键条件和差异，保留引用编号。限80字。",
    "OUTLINE": '把研究结果组织成一个对照章节，仅返回 JSON {"title":"具体题名","sections":[{"title":"章节标题","intent":"写作目的","block_ids":["block_1"]}]}。',
    "INTRO": "写研究引言，界定所给材料和待比较的两项前提，不写标题。确保正文110至150字。",
    "SECTION": "撰写比较正文。分别说明教材中两种方法的适用前提、区别、误用风险。紧跟原文引用形如 [[CIT-1-01]]，必须引用两门课，标注用双层方括号且逐字复制材料编号，用原文术语，勿加外部信息。勿写标题，正文140至180字。",
    "CONCLUSION": "根据上述论证给出学习建议和证据局限。勿写标题，正文110至150字。",
}


class ConcurrentReport:
    """One evidence pass, then three writers. No reuse across students or turns."""
    def __init__(self,model,emit):
        self.model, self.emit = model,emit
        self.parts={}

    async def generate(self,stage,packet,publish):
        async def write(name, context):
            def token(value):
                self.emit(dict(kind="native_delta",role="research",stage=name,chars=len(value)))
            result=await self.model.generate(name,context,token)
            if not isinstance(result,str) or not result.strip():
                raise ValueError("Empty report stage")
            self.emit(dict(kind="phase",role="research",stage=name))
            return result

        if stage=="FINISH":
            result=await write(stage,packet)
            validate_marks(result,len(packet["sources"]))
            self.title=result.splitlines()[0].strip("# *《》【】标题：:")[:48]
            if not self.title or any(x in self.title for x in ("<","[","http")):
                self.title="课程前提与应用范围"
        elif stage=="OUTLINE":
            if not packet["previous"].get("FINISH"):
                raise ValueError("Missing research evidence")
            result=json.dumps(dict(title=self.title,sections=[dict(title="条件对照",
                intent="区分适用条件、反例和局限",block_ids=["block_1"])]),ensure_ascii=False)
        else:
            if stage=="INTRO" and not self.parts:
                # The original pipeline still consumes, validates and assembles
                # the sections in order. None may read a sibling's partial draft.
                if set(packet["previous"])!={"FINISH","OUTLINE"}:
                    raise ValueError("Unconfirmed outline")
                async with asyncio.TaskGroup() as group:
                    pending={name:group.create_task(write(name,dict(packet,
                               previous=dict(packet["previous"]),sources=list(packet["sources"]))))
                             for name in ("INTRO","SECTION","CONCLUSION")}
                self.parts={k:t.result() for k,t in pending.items()}
            result=self.parts.pop(stage)
        publish(result)
        return result


class CourseTransport:
    """A request-local OpenAI stream port. Forward only authorized data, not ambient prompts."""
    def __init__(self, model, role, packet, emit):
        self.concurrent=role=="research" and getattr(model,"parallel_report",False)
        self.model = ConcurrentReport(model,emit) if self.concurrent else model
        self.role = role
        self.stage = "FINISH" if role == "research" else role
        self.packet = packet
        self.emit = emit
        self.completed = {}
        self.started = set()
        self.chat = SimpleNamespace(completions=self)

    async def create(self, **options):
        stage = self.stage
        if stage not in PROMPTS or stage in self.started or options.get("tools"):
            raise ValueError("Unrequested model step")
        self.started.add(stage)
        # The course research topic, block findings and outline feed the next phase.
        packet = {**self.packet, "previous": {k: v[:110] for k, v in self.completed.items()}}
        return self._stream(stage, packet)

    async def _stream(self, stage, packet):
        from openai.types.chat import ChatCompletionChunk
        queue = asyncio.Queue()
        async def produce():
            try:
                self.completed[stage] = await self.model.generate(stage, packet, queue.put_nowait)
            finally:
                queue.put_nowait(None)

        def chunk(text, stop=None):
            return ChatCompletionChunk(id="course", created=0, model=pilot.CHAT,
                                       object="chat.completion.chunk",
                                       choices=[dict(index=0, delta=dict(content=text), finish_reason=stop)])
        job = asyncio.create_task(produce())
        try:
            if self.role == "research":
                heading = {"INTRO": "## 1. 引言", "SECTION": "## 2. 条件对照", "CONCLUSION": "## 3. 结论"}
                prefix = heading[stage] + "\n\n" if stage in heading else ""
                yield chunk(stage + "\n" + prefix)
            while (text := await queue.get()) is not None:
                if not self.concurrent:
                    self.emit(dict(kind="native_delta", role=self.role, stage=stage, chars=len(text)))
                yield chunk(text)
            await job
            if not self.concurrent:
                self.emit(dict(kind="phase",role=self.role,stage=stage))
            yield chunk("", "stop")
        finally:
            if not job.done():
                job.cancel()
            with suppress(asyncio.CancelledError):
                await job


def _chat_factory(transport):
    from deeptutor.agents.chat.agentic_pipeline import AgenticChatPipeline

    class ScopedChat(AgenticChatPipeline):
        def _build_openai_client(self):
            return transport

        def _compose_enabled_tools(self, context):
            return []

        async def _exec_allowed(self, context):
            return False

        async def _prepare_deferred_tools(self, context):
            return None

        def _build_loop_messages(self, *, context, **kwargs):
            self._model_turn_start = 1
            return [{"role": "system", "content": PROMPTS[transport.stage]},
                    {"role": "user", "content": context.user_message}]

    def factory(**kwargs):
        kwargs.update(max_rounds=2, llm_config=SimpleNamespace(model=pilot.CHAT, binding="openai"))
        instance = ScopedChat(**kwargs)
        instance.registry = ToolRegistry()
        return instance
    return factory


def _research_factory(transport):
    from deeptutor.agents.research.pipeline import ResearchPipeline

    class CourseResearch(ResearchPipeline):
        def _build_client(self):
            return transport

        async def _prepare_research_providers(self, context):
            return None

        def _block_tool_names(self):
            return []

        async def _drive_queue(self, *, citations, **kwargs):
            for i, text in enumerate(transport.packet["sources"], 1):
                key = citations.generate_research_citation_id("block_1")
                trace = SimpleNamespace(query="课程研究", summary=f"材料 {i}", timestamp=0)
                if not citations.add_citation(key, "rag", trace, "", {"sources":[{"text":text}]}):
                    raise ValueError("Invalid course citation")
            return await super()._drive_queue(citations=citations, **kwargs)

        async def _run_labeled_step(self, *, protocol, **kwargs):
            transport.stage, = protocol.final
            return await super()._run_labeled_step(protocol=protocol, **kwargs)

    def factory(**kwargs):
        instance = CourseResearch(**kwargs, llm_config=SimpleNamespace(model=pilot.CHAT, binding="openai"))
        instance.registry = ToolRegistry()
        return instance
    return factory


class Mismatch(ValueError):
    """A checked disagreement can be corrected. Transport errors cannot."""


def _verify_code(text, code):
    from .team import _code_review
    report, status = _code_review(code)
    lines=set(re.findall(r"第\s*(\d+)\s*行",text))
    if (not lines or not lines.issubset(set(re.findall(r"第 (\d+) 行",report)))
            or re.search(r"(?:\^|异或)(?:符号)?(?:是|表示|等于|就是)(?:乘方|平方|幂)",text)):
        raise Mismatch("Conflicting code line or operator")
    if re.search(r"\^.{0,12}(?:不是|并非|不表示|并不代表)(?:按位)?异或", text):
        raise Mismatch("Conflicting operator explanation")
    rules = {"异或": ("异或", "**"), "除数为零": ("零",), "可变默认值": ("默认",),
             "语法未通过": ("语法",)}
    for line, issue in re.findall(r"第 (\d+) 行([^。]+)", report):
        if any(k in issue and all(x in text for x in words) for k,words in rules.items()):
            if re.search(rf"第\s*{line}\s*行", text) and not re.search("已运行|已执行|无需修改", text):
                return
    raise Mismatch("Unconfirmed code diagnosis")


def checked_code(text,code):
    """Keep the audited diagnosis, deriving integer examples from the operator only."""
    import ast
    _verify_code(text,code)
    if "异或" not in text:
        return text
    try:
        tree=ast.parse(code)
    except (SyntaxError,ValueError,RecursionError) as exc:
        raise Mismatch("Invalid operator example") from exc
    # The surrounding program is neither executed nor assumed to return the subexpression.
    squares=[node for node in ast.walk(tree) if isinstance(node,ast.BinOp)
             and isinstance(node.op,ast.BitXor) and isinstance(node.left,ast.Name)
             and isinstance(node.right,ast.Constant) and type(node.right.value) is int
             and node.right.value==2 and re.search(rf"第\s*{node.lineno}\s*行",text)]
    if len(squares)!=1:
        return text
    head=re.split(r"(?:边界测试|测试用例|边界用例|例如|举例)[：:]?",text,maxsplit=1)[0].strip()
    _verify_code(head,code)
    examples="，".join(f"{v} ^ 2 = {v ^ 2}，{base} ** 2 = {v ** 2}"
                      for v,base in ((0,"0"),(-1,"(-1)")))
    return head+"\n静态核对该行的整数运算（未运行程序）"+examples+"。"


def validate_marks(text, count):
    allowed = {f"CIT-1-{i:02d}" for i in range(1,count+1)}
    marks = re.findall(r"\[\[(CIT-\d+-\d+)\]\]",text)
    if text.count("CIT-") != len(marks) or set(marks)-allowed:
        raise Mismatch("Unregistered source")
    return marks


def check_values(text, expected):
    # A numeric prefix or two contradictory conclusions cannot pass a recheck.
    number=r"(-?\d+(?:\.\d+)?)(?=[ \t]*(?:焦耳)?[ \t]*(?:[。；，、\n]|$))"
    answers=re.findall(r"最终结果为\s*"+number,text)
    from decimal import Decimal
    values=[Decimal(str(x)) for x in expected]
    labels=r"(?:(?:答案|结论|(?<!最终)结果)(?:为|是|[：:])|最终得到)\s*(?=-?\d)"
    other=re.findall(labels+number,text)
    if (not values or list(map(Decimal,answers))!=values or text.count("最终结果为")!=len(values)
            or len(other)!=len(re.findall(labels,text)) or set(map(Decimal,other))-set(values)):
        raise Mismatch("Solve verification failed")


def check_links(text,quotes):
    """Flag references whose attached concept clearly belongs to another passage."""
    from .lesson_agents import features
    validate_marks(text,len(quotes))
    features_by_row=[set(features(q)) for q in quotes]
    for match in re.finditer(r"\[\[CIT-1-(\d+)\]\]",text):
        prev=re.split(r"[。！？；\n]|\]\]",text[:match.start()])[-1].strip(" ，,：")
        if not prev:
            continue
        keys=set(features(prev))
        scores=[len(keys & item) for item in features_by_row]
        if max(scores,default=0)>=3 and scores[int(match[1])-1]==0:
            raise Mismatch("Citation conflicts with passage")


def qualify(text):
    """Correct two common overclaims without touching the quoted course excerpts."""
    if "链式法则" in text:
        text=re.sub(r"链式法则(?:必然)?要求(?:先)?识别内外层函数(?:并|再|后)相乘",
                    "链式法则要求内函数在求导点可导、外函数在相应函数值处可导，计算时将两处导数相乘",text)
    if "链式法则" in text and "连续可微" in text:
        text = re.sub(r"(链式法则|前者)(?:仅|只)?(?:针对|适用于|要求|必须是)连续可微函数",
                      r"\1要求内函数在求导点可导、外函数在对应函数值处可导",text)
        if "连续可微" in text and "条件补充：链式法则" not in text:
            text += "\n\n条件补充：链式法则只需内外函数在相应点可导，导数连续是更强的条件。"
    if "二分查找" in text and "左闭右开" in text:
        # Retain the course convention but distinguish it from the algorithm's precondition.
        text=re.sub(r"二分查找(?:算法)?(?:严格依赖|必须|一定要|要求)([^。；\n\[]{0,26}?)左闭右开(?:区间)?(?:逻辑)?",
                    "二分查找依赖有序性，本例选用左闭右开区间",text)
        if "核对边界：也可以使用双闭区间" not in text:
            text+="\n\n核对边界：也可以使用双闭区间。要让初值、循环条件和边界更新始终遵循同一种约定。"
    if "二分查找" in text and "无序" in text:
        text=re.sub(r"(无序[^。；\n]{0,52}?)(?:均|必然|一定|必定|都)会导致(?:结果|结论)错误",
                    r"\1可能导致结果错误",text)
        text=re.sub(r"(无序[^。；\n]{0,25}?)(?:将|一定|必然|必定)(?:会)?失效",r"\1可能漏掉目标",text)
        text = re.sub(r"(?:将|一定|必然|必定)(?:会)?导致([^。；\n]{0,20}搜索失败)",r"可能导致\1",text)
    return text


def _report(client, text, course_ids):
    known = {f"CIT-1-{i:02d}": cid for i,cid in enumerate(course_ids,1)}
    cited = set()
    for stage in ("INTRO", "SECTION", "CONCLUSION"):
        raw = client.completed[stage]
        ids = validate_marks(raw,len(known))
        if (len(raw)<80
                or re.search(r"https?://|doi:|arXiv|据统计|研究表明|论文指出",raw,re.I)):
            raise Mismatch("Report scope")
        if stage=="SECTION":
            cited.update(ids)
    if not cited or {known[k] for k in cited} != set(course_ids):
        raise Mismatch("Insufficient citation coverage")
    body = text.split('<details id="references"',1)[0].strip()
    body = re.sub(r'\[\[\d+\]\(#ref-cit-(\d+-\d+) "citation"\)\]',r'[[CIT-\1]]',body)
    if any(f"[[{k}]]" not in body for k in cited):
        raise Mismatch("Citation lost")
    return qualify(body)


async def execute(role, model, question, code, quotes, emit, *, course_ids=None, correction=False):
    from deeptutor.agents.chat.capability import ChatCapability
    from deeptutor.capabilities.solve.capability import DeepSolveCapability, resolve_solve_session_id
    from deeptutor.agents.research.capability import DeepResearchCapability

    cap = {"solve": DeepSolveCapability, "research": DeepResearchCapability, "code": ChatCapability}[role]()
    packet = dict(question=question, sources=quotes, code=code if role=="code" else "")
    if correction:
        packet["correction"] = True
    client = CourseTransport(model, role, packet, emit)
    cap.pipeline_factory = (_research_factory if role=="research" else _chat_factory)(client)
    cap.course_only = True
    context = UnifiedContext(session_id=uuid4().hex, user_message=question, active_capability=cap.name,
                             language="zh", ui_language="zh", enabled_tools=[], allowed_builtin_tools=[])
    context.runtime.turn_id = uuid4().hex
    if role == "research":
        context.config_overrides = dict(mode="comparison", depth="quick",
                                        confirmed_outline=[dict(title="课程材料对照", overview=question)])
    if role == "solve":
        from deeptutor.capabilities.solve.tools import SolvePlanTool, SolveFinishStepTool
        sid = resolve_solve_session_id(context)
        planned = await SolvePlanTool().execute(
            _solve_session_id=sid, analysis="依据给定课程材料复算",
            steps=[dict(goal="明确条件并推导"), dict(goal="独立核对最终数值")])
        if not planned.success:
            raise ValueError("Solve plan unavailable")
    bus = StreamBus()
    with TemporaryDirectory(prefix="cn-course-") as root:
        context.runtime.workspace = SimpleNamespace(output_dir=root, logical_output_dir="outputs/course")
        try:
            await cap.run(context, bus)
        finally:
            await bus.close()
    results = [e.metadata async for e in bus.subscribe() if e.type == StreamEventType.RESULT]
    if not results or bus.result_completion is False:
        raise ValueError("Missing capability result")
    result = results[-1]
    meta = result.get("metadata", {})
    if (not result.get("response") or result.get("outline_preview") or meta.get("partial")
            or not client.completed or role=="research" and not all(
                k in client.completed for k in ("FINISH","OUTLINE","INTRO","SECTION","CONCLUSION"))):
        raise ValueError("Incomplete native result")
    if role == "solve":
        from .team import _calculations
        checks = _calculations(question, [dict(quote=q) for q in quotes])
        check_values(result["response"],[c["value"] for c in checks])
        for i, title in enumerate(("推导已返回", "独立数值一致"), 1):
            finished = await SolveFinishStepTool().execute(
                _solve_session_id=sid, step_id=f"S{i}", summary=title)
            if not finished.success:
                raise ValueError("Solve progress lost")
    text = result["response"]
    if role!="research":
        validate_marks(text,len(quotes))
    if role=="code":
        text=checked_code(text,code)
    if role=="research":
        check_links(client.completed["SECTION"],quotes)
        text = _report(client,text,course_ids or [0]*len(quotes))
    return dict(capability=cap.name, text=text, blocks=meta.get("block_count",0),
                citations=meta.get("citation_count",0), stages=list(client.completed), concurrent=bool(client.concurrent))



async def dispatch(model, task, trace, branches, question, code, sources, emit):
    """Keep the upstream results separate from local teaching and comparison text."""
    from .agent_runtime import collaborate
    from . import personal
    quotes = [s["quote"] for s in sources]
    course_ids = [s["course_id"] for s in sources]
    fixed = []
    eligible = [b for b in branches if b["role"] in ("solve","code","research")
                and b["status"]=="done" and (b["role"]=="code" or not personal.conflicts(sources))]
    async def run(b):
        role = b["role"]
        async def call(correction=False):
            return await execute(role,model,question,code,quotes,emit,
                                 course_ids=course_ids,correction=correction)
        async def work():
            try:
                return await call()
            except Mismatch:
                if role=="research":
                    raise
                fixed.append(role)
                return await call(True)
        start = perf_counter()
        emit(dict(role=role))
        try:
            output = await asyncio.wait_for(
                collaborate(role,"native_"+role,work,task_id=task),timeout=125)
            b.update(verified=True,native=output)
            emit(dict(kind="checked",role=role,text=output["text"]))
        except Exception:
            b.update(verified=False,status="recovered")
            b["steps"].append("原版执行未完成或核验未通过，仅保留本机分析。")
        finally:
            trace.append(dict(role="ai_"+role,ms=round(1000*(perf_counter()-start)),failed=not b.get("verified")))
    await asyncio.gather(*(run(b) for b in eligible))
    return dict(mode="native" if eligible else "fallback", reviewed=bool(eligible) and all(b["verified"] for b in eligible),
                retried=next(iter(fixed),None), corrections=fixed, waves=[[b["role"] for b in branches]])
