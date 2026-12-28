"""Local 06-H review launcher. --check and default mode require no key."""
import argparse
from contextlib import ExitStack, closing
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from tempfile import mkdtemp
from threading import Thread
from time import sleep, monotonic
from urllib.request import ProxyHandler, build_opener

from scripts import cn_study_pilot as pilot

PROJECT = Path(__file__).resolve().parents[1]
STARTUP = PROJECT / "artifacts/web-06h/live"
LIVE = PROJECT / "artifacts/web-06h/live-browser"
HOST = "127.0.0.1"
API, WEB = 18911, 18912
CASES = (
    ("空栈", "空栈弹出时怎样处理？",
     "栈按后进先出的次序存放元素。\n空栈弹出时返回空标记，栈内元素数量保持为零。\n队列通常从尾部加入元素。"),
    ("数学", "函数在一点的导数有什么几何意义？",
     "定积分可以描述曲线下方的有向面积。\n函数在一点的导数表示该点处切线的斜率。\n等比数列的相邻项之比称为公比。"),
    ("经济", "机会成本如何定义？",
     "固定成本不随短期产量改变。\n机会成本是选择某方案时放弃的其他可行方案中的最高收益。\n总收入等于单价乘以销量。"),
    ("物理", "物体系统满足什么条件时动量守恒？",
     "速度是描述位置随时间变化的物理量。\n当系统所受合外力为零时，系统的总动量守恒。\n弹簧振动可以用周期描述。"),
)


class WebBudget(pilot.Budget):
    def policy(self):
        return {"llm":(12,16000), "embedding":(8,1250)}, 250000


class WebClient(pilot.Client):
    source = "cn06h"
    budget_class = WebBudget

    @staticmethod
    def allows(question, excerpts):
        return bool(excerpts) and any(question == q and
            (excerpts == text.splitlines() or len(excerpts)==1 and excerpts[0] in text.splitlines())
            for _, q, text in CASES)

    def check_budget(self, rb):
        limits = rb.load_budget_config()
        if (self.budget.root != LIVE or not rb.budget_path().resolve().is_relative_to(LIVE)
                or (limits.llm_max_calls,limits.embedding_max_calls,limits.live_max_calls)!=(12,8,20)
                or (LIVE/"STOP").exists()):
            raise pilot.Stop("06-H 账本不符或已结束")

    async def embed(self, strings):
        if not any(strings == [q] or strings == text.splitlines() or
                   len(strings)==1 and strings[0] in text.splitlines() for _,q,text in CASES):
            raise pilot.Stop("禁止发送非授权向量输入")
        return await super().embed(strings)

    async def ask(self, role, instruction, material):
        if (role not in {"教学员","练习员","核验员"}
                or set(material) - {"问题","原文","讲解","题目"}
                or not self.allows(material["问题"],[material["原文"]])):
            raise pilot.Stop("禁止发送非授权讲义")
        return await super().ask(role,instruction,material)


def prepare(live):
    if live:
        if (os.getenv("CAMPUS_MODEL_STOP")=="1" or os.getenv("DEEPTUTOR_MODEL_RUNTIME_MODE")=="offline_test"
                or pilot.current_day()!=pilot.PRICED_DATE):
            raise pilot.Stop("未通过实测日期或模式检查")
        if LIVE.exists():
            raise pilot.Stop("06-H 真实验证已锁定，不重复执行")
        # The first launch stopped before Chrome opened. Require its intact zero-call ledger.
        if not (STARTUP/"STOP").is_file():
            raise pilot.Stop("初始进程未结束")
        with closing(sqlite3.connect((STARTUP/"round.sqlite3").as_uri()+"?mode=ro", uri=True)) as db:
            if db.execute("SELECT count(*) FROM calls").fetchone() != (0,):
                raise pilot.Stop("已发生过实测，禁止重新开始")
        root=LIVE
        root.mkdir(parents=True)
        os.environ.update(DEEPTUTOR_MODEL_RUNTIME_MODE="live_test", DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED="1",
                          DEEPTUTOR_MODEL_BUDGET_ENABLED="1",DEEPTUTOR_MODEL_BUDGET_LIVE_MAX_CALLS="20",
                          DEEPTUTOR_MODEL_BUDGET_LLM_MAX_CALLS="12",DEEPTUTOR_MODEL_BUDGET_EMBEDDING_MAX_CALLS="8")
    else:
        parent=PROJECT/".pytest_tmp"
        parent.mkdir(exist_ok=True)
        root=Path(mkdtemp(prefix="cn06h-review-",dir=parent))
        os.environ.update(DEEPTUTOR_MODEL_RUNTIME_MODE="offline_test",CAMPUS_MODEL_STOP="1",
                          DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED="0",LIVE_MODEL_AUTHORIZATION="PENDING",
                          DEEPTUTOR_REGRESSION_MODE="OFFLINE")
    temp = root / "tmp"
    temp.mkdir()
    os.environ.update(TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp))
    os.environ.pop("DEEPTUTOR_CN_PILOT_FILE",None)
    os.environ.update(DEEPTUTOR_HOME=str(root),DEEPTUTOR_CN_STUDY="1",NEXT_TELEMETRY_DISABLED="1",
                      LITELLM_LOCAL_MODEL_COST_MAP="True",NO_PROXY="127.0.0.1,localhost,::1",
                      PRODUCTION_AUTO_ROUTING_ALLOWED="False")
    return root


def seed(root, *, term="06-H"):
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.services.cn_study.store import DoubtStore
    from deeptutor.services.path_service import get_path_service
    from deeptutor.services.setup.init import init_user_directories
    from deeptutor.services.workspace.context import current_workspace_id

    home=get_path_service().get_user_root()
    if not home.resolve().is_relative_to(root):
        raise RuntimeError("非隔离目录")
    init_user_directories()
    user=get_current_user()
    store=DoubtStore(home,user.id,user.generation,current_workspace_id())
    if not store.catalog():
        store.course_change("",0,"create",dict(course="大学课程自习",term=term))
    if term != "06-H":
        return
    (root/"materials.json").write_text(json.dumps(CASES,ensure_ascii=False),encoding="utf8")
    (root/"课堂示例.md").write_text(CASES[0][2],encoding="utf8")


def stop(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            # Long-lived browser streams can keep Next.js draining forever.
            child.kill()
            child.wait()


def serve(root,check,live, *, batch="06-H", ports=(API, WEB), trial=False, browser_script=None, dist_dir=None):
    import uvicorn
    from deeptutor.services.cn_study import lesson_agents
    from deeptutor.services.llm import request_budget as rb

    if live:
        gate=WebClient(root,*pilot.prompt("北京百炼 · 仅限四组模拟材料",batch="06-H",
                  caps="qwen3.7-plus ≤ 12 次    text-embedding-v4 ≤ 8 次    合计 ≤ 0.25 元"))
        gate.check_budget(rb)
        lesson_agents.provider=gate
    api_port, web_port = ports
    release = batch.lower().replace("-","")
    dist_dir = dist_dir or f".next-cn{release}-build"
    api=f"http://{HOST}:{api_port}"
    origin=f"http://{HOST}:{web_port}"
    with ExitStack() as stack:
        log=stack.enter_context((root/"frontend.log").open("wb"))
        server=uvicorn.Server(uvicorn.Config("deeptutor.api.main:app",host=HOST,port=api_port,
                                            access_log=False,log_level="error"))
        thread=Thread(target=server.run,daemon=True)
        thread.start()
        try:
            def wait_until(base):
                opener=build_opener(ProxyHandler({}))
                end=monotonic()+100
                while thread.is_alive() and monotonic()<end:
                    try:
                        with opener.open(base+"/api/question-notebook/practice/cn/v1/courses",timeout=3) as r:
                            if b"courses" in r.read():
                                return
                    except OSError:
                        pass
                    sleep(.6)
                raise RuntimeError("服务未就绪")
            wait_until(api)
            env=os.environ|dict(HOSTNAME=HOST,PORT=str(web_port),DEEPTUTOR_API_BASE_URL=api,
                                NEXT_PUBLIC_API_BASE=api,BACKEND_PORT=str(api_port))
            # The Python LLM client exports SDK defaults during startup.
            # The standalone frontend only needs the backend URL.
            for name in ("OPENAI_API_KEY", "DASHSCOPE_API_KEY", "ARK_API_KEY", "DEEPTUTOR_CN_CATALOG_PATH"):
                env.pop(name, None)
            frontend=subprocess.Popen(["node",f"{dist_dir}/standalone/server.js"],cwd=PROJECT/"web",
                env=env,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
            stack.callback(stop,frontend)
            wait_until(origin)
            url=origin+{"06-X": "/", "06-W": "/", "06-V": "/learning/student"}.get(batch, "/learning/practice")
            if check or live:
                script=browser_script or PROJECT/f"docs/agent/evidence/web-{release}-1218/browser.cjs"
                subprocess.run(["node",str(script),url,"live" if (live or trial) else "offline"],
                               cwd=PROJECT,check=True,timeout=520)
            else:
                import webbrowser
                print(url,"在课程资料与复习中选择文件。按 Ctrl+C 结束。",flush=True)
                if batch not in ("06-W", "06-X") or os.getenv("DEEPTUTOR_CN_SKIP_OPEN") != "1":
                    webbrowser.open(url)
                while thread.is_alive() and frontend.poll() is None:
                    sleep(1)
        finally:
            server.should_exit=True
            thread.join(timeout=12)
            lesson_agents.provider=None


def main():
    parser=argparse.ArgumentParser()
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument("--check",action="store_true")
    modes.add_argument("--live",action="store_true")
    args=parser.parse_args()
    if not (PROJECT/"web/.next-cn06h-build/standalone/server.js").is_file():
        raise SystemExit("请先构建 .next-cn06h-build")
    for p in (API,WEB):
        with socket.socket() as s:
            s.bind((HOST,p))
    root=prepare(args.live)
    print("本地课程演练目录",root,flush=True)
    try:
        seed(root)
        serve(root,args.check,args.live)
    finally:
        if args.live:
            (root/"STOP").touch()
            print(WebBudget(root).summary())


if __name__=="__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except pilot.Stop as exc:
        print(str(exc))
        sys.exit(2)
    except Exception as exc:
        print("Web verification stopped",type(exc).__name__)
        sys.exit(3)
