"""06-J local teaching desk. No automatic model discovery. One sealed experiment."""
import argparse
import json
import socket
import sys
from pathlib import Path
from tempfile import mkdtemp

from scripts import cn_study_tutor as tutor
from scripts.cn_study_tutor import pilot, web

TRIAL = tutor.PROJECT / "artifacts/web-06j/trial"
PORTS = 18931,18932
QUESTIONS = (*tutor.QUESTIONS[:2],
    "学生对复合函数求导时只算外层，漏乘内层导数，如何纠错？",
    "换成复合函数 f(x)=(3x+1)² 在 x=2 处的导数，用链式法则如何计算？",
    *tutor.QUESTIONS[2:])
QUERIES = tuple("上次问题："+QUESTIONS[i-1]+"。本次追问："+q if 1<=i<=3 else q
                for i,q in enumerate(QUESTIONS))
CAPS = "qwen3.7-plus ≤ 12 次    text-embedding-v4 ≤ 6 次    合计 ≤ 0.20 元"


class SessionBudget(pilot.Budget):
    def policy(self):
        return {"llm":(12,16000),"embedding":(6,1250)},200000


class DeskClient(pilot.Client):
    compact = personal = True
    browser_origin = f"http://{web.HOST}:{PORTS[1]}"
    source = "cn06j"
    trial_root = TRIAL
    embedding_limit = 6
    text_limit = 12
    budget_class = SessionBudget

    def __init__(self, root, workspace, key, *, trial):
        self.trial = trial
        self.completed = {}
        self.pending = {}
        super().__init__(root,workspace,key)

    def check_budget(self,rb):
        limits=rb.load_budget_config()
        home=self.trial_root if self.trial else tutor.LIBRARY
        root=self.budget.root
        valid=root==self.trial_root if self.trial else root.parent==tutor.LIBRARY/"sessions"
        if (not valid or (root/"STOP").exists() or not rb.budget_path().resolve().is_relative_to(home)
                or not rb.live_test_authorized() or not limits.enabled
                or (limits.llm_max_calls,limits.embedding_max_calls,limits.live_max_calls)!=(self.text_limit,self.embedding_limit,self.text_limit+self.embedding_limit)):
            raise pilot.Stop("授权、预算或目录不符")

    def allows(self,question,strings):
        if not strings or len(strings)>6 or len(question.encode())>2100:
            return False
        if not self.trial:
            return True
        if question not in QUERIES:
            return False
        i=QUERIES.index(question)
        permitted=tutor.PAGES.values() if i<4 else tutor.NOTES[i-4].splitlines()
        return set(strings)<=set(permitted)

    async def embed(self,strings):
        if not strings or not self.allows(strings[0],strings[1:]):
            raise pilot.Stop("向量请求超出范围")
        return await super().embed(strings)

    def _allow_history(self,q,turns):
        i=QUERIES.index(q)
        previous=range(i) if 1<=i<=3 else ()
        return len(turns)==len(previous) and all(
            n in self.completed and turns[n]==[QUESTIONS[n][:48],self.completed[n][:48]]
            for n in previous)

    async def ask(self,role,instruction,material):
        q=material.get("问题","")
        texts=material.get("资料")
        if (role not in {"教学员","核验员"} or not self.allows(q,texts)
                or set(material)-{"问题","资料","对话"}!=({"讲解","题目"} if role=="核验员" else set())):
            raise pilot.Stop("问答超出范围")
        if self.trial:
            if not self._allow_history(q,material.get("对话",[])):
                raise pilot.Stop("对话来源不符")
            if role=="核验员":
                draft=self.pending[q]
                if any(draft.get(k)!=v for k,v in material["讲解"].items()):
                    raise pilot.Stop("讲解来源不符")
                blank=material["题目"]
                if "____" not in blank or not any(blank==texts[0].replace(texts[0][i:i+n],"____")
                          for i in range(len(texts[0])) for n in range(2,9)):
                    raise pilot.Stop("练习来源不符")
        result=await super().ask(role,instruction,material)
        if self.trial:
            if role=="教学员":
                self.pending[q]=result
            elif result.get("ok") is True:
                self.completed[QUERIES.index(q)]=material["讲解"]["lesson"]
        return result


def main(*,batch="06-J",ports=PORTS,client_type=DeskClient,caps=CAPS):
    p=argparse.ArgumentParser(allow_abbrev=False)
    modes=p.add_mutually_exclusive_group()
    for name in ("trial","check","personal-ai"):
        modes.add_argument("--"+name,action="store_true")
    args=p.parse_args()
    mode="trial" if args.trial else "check" if args.check else "personal" if args.personal_ai else "offline"
    dist=".next-cn"+batch.lower().replace("-","")+"-build"
    if not (tutor.PROJECT/"web"/dist/"standalone/server.js").is_file():
        raise pilot.Stop("请先构建 "+dist)
    for port in ports:
        with socket.socket() as sock:
            sock.bind((web.HOST,port))
    root=tutor.prepare(mode,trial_root=client_type.trial_root,tag=batch,embedding_limit=client_type.embedding_limit,
                       text_limit=client_type.text_limit, priced_date=client_type.priced_date)
    print(batch,mode,root,flush=True)
    budget=root if args.trial else None
    try:
        web.seed(root,term=batch)
        if args.trial or args.check:
            tutor.fixtures(root)
            (root/"questions.json").write_text(json.dumps(dict(questions=getattr(client_type,"trial_questions",QUESTIONS),files=tutor.NAMES),
                        ensure_ascii=False),encoding="utf8")
        if args.trial or args.personal_ai:
            from deeptutor.services.cn_study import lesson_agents
            from deeptutor.services.llm import request_budget as rb
            if args.personal_ai:
                from tkinter import messagebox
                day=pilot.current_day()
                if not messagebox.askyesno("仅本次个人学习",
                        "将向北京百炼发送你勾选的问题、相关教材片段及所选追问上下文。只使用有权分享的材料。"
                        "\n需核对每百万 Token 单价，文本输入 2 元、输出 8 元，向量 0.5 元。"
                        "\n"+caps+"\n仅在价格一致且同意付费时确认。",default="no"):
                    return
                (root/"sessions").mkdir(exist_ok=True)
                budget=Path(mkdtemp(dir=root/"sessions"))
            title=getattr(client_type,"trial_title","北京百炼 · 三份模拟教材与六次问答") if args.trial else "北京百炼 · 逐题授权的个人资料"
            client=client_type(budget,*pilot.prompt(title,batch=getattr(client_type,"window_title",batch),caps=caps,
                  button="开始模拟课程验证" if args.trial else "启用本次个人学习"),trial=args.trial)
            if args.personal_ai:
                client.priced_date=day
            client.check_budget(rb)
            lesson_agents.provider=client
        web.serve(root,args.trial or args.check,False,batch=batch,ports=ports,trial=args.trial,
                  browser_script=getattr(client_type,"browser_script",None))
    finally:
        if budget:
            (budget/"STOP").touch()
            print(client_type.budget_class(budget).summary())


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
