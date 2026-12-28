"""06-I local course launcher. Offline unless a dedicated interactive mode is selected."""
import argparse
import json
import os
from pathlib import Path
import socket
import sys
from tempfile import mkdtemp

from scripts import cn_study_pilot as pilot, cn_study_web as web

PROJECT = web.PROJECT
ROOT = PROJECT / "artifacts/web-06i"
TRIAL = ROOT / "trial"
LIBRARY = ROOT / "private"
PORTS = 18921,18922
QUESTIONS = (
    "用幂函数求导法则算出平方函数在自变量为三时的导数；再用链式法则说明复合函数求导还要乘什么？",
    "继续用链式法则，求复合函数 f(x)=(2x+1)² 在 x=2 处的导数。",
    "根据矩阵乘法规则，第一行是 (1,2)，第二列是 (3,4) 的转置，乘积的第一行第二列是多少？",
    "质量为二千克，速度为负三米每秒，动能是多少焦耳？为什么不是负数？",
)
FOLLOW = "上次问题："+QUESTIONS[0]+"。本次追问："+QUESTIONS[1]
PAGES = {
    2: "幂函数求导法则给出平方函数的导数为自变量的两倍。",
    141: "链式法则要求复合函数求导时将外层导数乘以内层导数。",
}
NOTES = (
    "转置矩阵通过交换矩阵的行和列得到。\n矩阵乘法规则是左矩阵对应行与右矩阵对应列进行点积，即对应元素乘积求和。\n单位矩阵主对角元素都是一。",
    "速度的正负表示选定方向。\n动量是质量与速度的乘积。\n动能等于质量乘以速度的平方再除以二，因此动能非负。",
)
NAMES = ("微积分讲义.pdf","矩阵运算.md","力学笔记.txt")
FILL = "本节整理数列收敛与无穷级数的学习笔记。"


def fixtures(root):
    import pymupdf
    with pymupdf.open() as pdf:
        for n in range(1,145):
            page=pdf.new_page()
            page.insert_text((30,64),PAGES.get(n,FILL),fontname="china-s",fontsize=11)
        (root/NAMES[0]).write_bytes(pdf.tobytes(garbage=4,deflate=True))
    for name,note in zip(NAMES[1:],NOTES,strict=True):
        (root/name).write_text(note,encoding="utf8")
    (root/"questions.json").write_text(json.dumps(dict(questions=QUESTIONS,files=NAMES),ensure_ascii=False),
                                        encoding="utf8")


def allowed_material(question, strings):
    permitted = {
        QUESTIONS[0]:set(PAGES.values()), FOLLOW:set(PAGES.values()),
        QUESTIONS[2]:set(NOTES[0].splitlines()), QUESTIONS[3]:set(NOTES[1].splitlines()),
    }
    return bool(strings) and set(strings)<=permitted.get(question,set())


class TutorClient(pilot.Client):
    personal = True
    browser_origin = f"http://{web.HOST}:{PORTS[1]}"
    source = "cn06i"
    budget_class = web.WebBudget

    def __init__(self,root,workspace,key,*,trial):
        self.trial=trial
        super().__init__(root,workspace,key)

    def check_budget(self,rb):
        limits=rb.load_budget_config()
        home=TRIAL if self.trial else LIBRARY
        root=self.budget.root
        valid=root==TRIAL if self.trial else root.parent==LIBRARY/"sessions"
        if (not valid or (root/"STOP").exists() or not rb.budget_path().resolve().is_relative_to(home)
                or not rb.live_test_authorized() or not limits.enabled
                or (limits.llm_max_calls,limits.embedding_max_calls,limits.live_max_calls)!=(12,8,20)):
            raise pilot.Stop("授权、预算或目录不符")

    def allows(self,question,strings):
        return (bool(strings) and len(strings)<=6 and len(question.encode())<=2100
                and (not self.trial or allowed_material(question,strings)))

    async def embed(self,strings):
        if self.trial and not any(strings==[q] or allowed_material(q,strings)
                                  for q in (QUESTIONS[0], FOLLOW, *QUESTIONS[2:])):
            raise pilot.Stop("禁止发送未授权输入")
        return await super().embed(strings)

    async def ask(self,role,instruction,material):
        fields={"教学员":{"问题","资料"},"练习员":{"问题","原文","讲解"},"核验员":{"问题","资料","讲解","题目"}}
        pieces=material.get("资料") or [material.get("原文")]
        if (set(material)!=fields.get(role) or not self.allows(material["问题"],pieces)):
            raise pilot.Stop("教材未授权")
        return await super().ask(role,instruction,material)


def prepare(mode, *, trial_root=TRIAL, tag="06-I", embedding_limit=8, text_limit=12, priced_date=None, offline_root=None, personal_root=None):
    live=mode in {"trial","personal","lecture"}
    if live and (os.getenv("CAMPUS_MODEL_STOP")=="1" or
                 os.getenv("DEEPTUTOR_MODEL_RUNTIME_MODE")=="offline_test" or (mode=="trial" and pilot.current_day()!=(priced_date or pilot.PRICED_DATE))):
        raise pilot.Stop("模型已禁用或本次核价过期")
    if mode=="trial":
        if trial_root.exists():
            raise pilot.Stop(f"{tag} 试验已启动过，拒绝重发")
        trial_root.mkdir(parents=True)
        root=trial_root
    elif mode=="check":
        folder=PROJECT/".pytest_tmp"
        folder.mkdir(exist_ok=True)
        root=offline_root or Path(mkdtemp(prefix=f"cn{tag.lower().replace('-','')}-check-",dir=folder))
        root.mkdir(parents=True,exist_ok=True)
    else:
        root=personal_root or LIBRARY
        root.mkdir(parents=True,exist_ok=True)
    temp=root/"tmp"
    temp.mkdir(exist_ok=True)
    os.environ.pop("DEEPTUTOR_CN_PILOT_FILE",None)
    os.environ.update(DEEPTUTOR_HOME=str(root),TEMP=str(temp),TMP=str(temp),TMPDIR=str(temp),
                      DEEPTUTOR_CN_STUDY="1",NEXT_TELEMETRY_DISABLED="1",
                      LITELLM_LOCAL_MODEL_COST_MAP="True",NO_PROXY="127.0.0.1,localhost,::1",
                      PRODUCTION_AUTO_ROUTING_ALLOWED="False")
    if mode == "workspace":
        from deeptutor.services.llm import request_budget as rb
        if (not personal_root or os.getenv("CAMPUS_MODEL_STOP") == "1"
                or os.getenv("DEEPTUTOR_REGRESSION_MODE") == "OFFLINE"
                or rb.model_runtime_mode() is not rb.ModelRuntimeMode.NORMAL
                or (root / "STOP").exists()):
            raise pilot.Stop("本机通用模型已停止或运行模式不匹配")
        os.environ["DEEPTUTOR_MODEL_RUNTIME_MODE"] = "normal"
        os.environ.setdefault("DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED", "0")
    elif mode == "lecture":
        if (not personal_root or os.environ.get("DEEPTUTOR_CN_LECTURE_USAGE_ONLY") != "1"
                or os.environ.get("DEEPTUTOR_REGRESSION_MODE") == "OFFLINE"):
            raise pilot.Stop("未启用本机课件模式")
        os.environ.update(DEEPTUTOR_MODEL_RUNTIME_MODE="normal",
                          DEEPTUTOR_MODEL_BUDGET_ENABLED="1")
    elif live:
        os.environ.update(DEEPTUTOR_MODEL_RUNTIME_MODE="live_test",DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED="1",
                          DEEPTUTOR_MODEL_BUDGET_ENABLED="1",DEEPTUTOR_MODEL_BUDGET_LIVE_MAX_CALLS=str(text_limit+embedding_limit),
                          DEEPTUTOR_MODEL_BUDGET_LLM_MAX_CALLS=str(text_limit),DEEPTUTOR_MODEL_BUDGET_EMBEDDING_MAX_CALLS=str(embedding_limit))
    else:
        os.environ.update(DEEPTUTOR_MODEL_RUNTIME_MODE="offline_test",CAMPUS_MODEL_STOP="1",
                          DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED="0",LIVE_MODEL_AUTHORIZATION="PENDING",
                          DEEPTUTOR_REGRESSION_MODE="OFFLINE")
    return root


def main():
    p=argparse.ArgumentParser()
    modes=p.add_mutually_exclusive_group()
    modes.add_argument("--check",action="store_true")
    modes.add_argument("--trial",action="store_true")
    modes.add_argument("--personal-ai",action="store_true",help="个人本机模式，须在原生窗口单独确认费用")
    args=p.parse_args()
    mode="trial" if args.trial else "check" if args.check else "personal" if args.personal_ai else "offline"
    if not (PROJECT/"web/.next-cn06i-build/standalone/server.js").is_file():
        raise pilot.Stop("请先构建 .next-cn06i-build")
    for port in PORTS:
        with socket.socket() as sock:
            sock.bind((web.HOST,port))
    root=prepare(mode)
    print("06-I",mode,root,flush=True)
    budget=root if args.trial else None
    try:
        web.seed(root,term="06-I")
        if args.trial or args.check:
            fixtures(root)
        if args.trial or args.personal_ai:
            from deeptutor.services.cn_study import lesson_agents
            from deeptutor.services.llm import request_budget as rb
            if args.personal_ai:
                from tkinter import messagebox
                approved_day=pilot.current_day()
                if not messagebox.askyesno("仅本次本机个人学习",
                        "这会允许将勾选的问题和教材片段提交北京百炼，可能收费。\n仅可使用有权分享的资料。"
                        "\n请先核对当日每百万 Token 单价，文本输入 2 元、输出 8 元，向量 0.5 元。"
                        "\n仅当价格相同且同意付费时确认。\n本次启动最多 12 次文本、8 次向量，最高 0.25 元。确认启用？",default="no"):
                    return
                (root/"sessions").mkdir(exist_ok=True)
                budget=Path(mkdtemp(dir=root/"sessions"))
            title="北京百炼 · 三份模拟教材与四次问答" if args.trial else "北京百炼 · 逐题授权的个人资料"
            client=TutorClient(budget,*pilot.prompt(title,batch="06-I",
                button="开始模拟课程验证" if args.trial else "启用本次个人学习",
                caps="qwen3.7-plus ≤ 12 次    text-embedding-v4 ≤ 8 次    合计 ≤ 0.25 元"),trial=args.trial)
            if args.personal_ai:
                client.priced_date=approved_day
            client.check_budget(rb)
            lesson_agents.provider=client
        web.serve(root,args.trial or args.check,False,batch="06-I",ports=PORTS,trial=args.trial)
    finally:
        if budget:
            (budget/"STOP").touch()
            print(web.WebBudget(budget).summary())


if __name__=="__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except pilot.Stop as exc:
        print(str(exc))
        sys.exit(2)
    except Exception as exc:
        print("本机验证中断",type(exc).__name__)
        sys.exit(3)
