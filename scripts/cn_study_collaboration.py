"""06-P bounded collaboration review. Default offline. No persistent credentials."""
import argparse
import asyncio
from contextlib import closing
import json
import sqlite3
import ssl
from threading import Lock
from pathlib import Path
from tempfile import mkdtemp

import certifi

from scripts import cn_study_team as previous, cn_study_pilot as pilot

tutor = previous.tutor
ROOT = tutor.PROJECT / "artifacts/web-06p/trial"
SCRIPT = tutor.PROJECT / "docs/agent/evidence/web-06p-1219/browser.cjs"
DAY = "2026-12-19"
PORTS = 18991, 18992
FIRST = "求复合函数 f(x)=(2x+1)² 在 x=2 处的导数。对比二分查找和链式法则的课程资料，检查 Python 代码。"
SECOND = "先讲解二分查找要求数组有序的原因，再出一道练习题。"
CODE = "def square(x):\n    return x ^ 2"
BINARY = "二分查找要求数组有序，使用左闭右开区间，每次缩小区间。"


class Round(pilot.Budget):
    """Only previously admitted, still running calls can share a reservation window."""
    def __init__(self, root):
        super().__init__(root)
        self.active = set()
        self.lock = Lock()

    def reserve(self, kind):
        with self.lock, closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            pending = {r[0] for r in db.execute("SELECT ticket FROM calls WHERE actual IS NULL")}
            n, total = db.execute("SELECT count(*),coalesce(sum(reserved),0) FROM calls").fetchone()
            if (kind != "llm" or (self.root / "STOP").exists() or pending - self.active
                    or len(self.active) >= 3 or n >= 12 or total + 16000 > 200000):
                raise pilot.Stop("请求未结算、额度用尽或试验已停止")
            ticket = db.execute("INSERT INTO calls(kind,reserved) VALUES ('llm',16000)").lastrowid
            self.active.add(ticket)
            return ticket

    def finish(self, ticket, prompt, output):
        with self.lock:
            super().finish(ticket, prompt, output)
            self.active.remove(ticket)


class Trial(pilot.Client):
    source = "cn06p"
    priced_date = DAY
    budget_class = Round

    def __init__(self, root, workspace, key):
        super().__init__(root, workspace, key)
        self.lock = Lock()
        self.used = {}
        self.tls = ssl.create_default_context(cafile=certifi.where())

    def check_budget(self, rb):
        cfg = rb.load_budget_config()
        if (self.budget.root != ROOT or not rb.budget_path().resolve().is_relative_to(ROOT)
                or not cfg.enabled or not rb.live_test_authorized() or (ROOT/"STOP").exists()
                or (cfg.llm_max_calls, cfg.embedding_max_calls, cfg.live_max_calls) != (12,0,12)):
            raise pilot.Stop("06-P 预算目录或授权不符")

    async def request(self, stage, packet):
        from deeptutor.services.cn_study.team_ai import INSTRUCTIONS
        q = packet["question"]
        allowed = {BINARY, *tutor.PAGES.values()}
        if (q not in (FIRST, SECOND) or packet["code"] != (CODE if q == FIRST else "")
                or not packet["sources"] or not set(packet["sources"]) <= allowed
                or stage not in INSTRUCTIONS or set(packet) - {
                    "question", "code", "sources", "required", "parents", "correct", "candidates"}):
            raise pilot.Stop("超出模拟范围")
        with self.lock:
            used = self.used.setdefault(q, [])
            if len(used) >= 6 or (stage == "plan") != (not used):
                raise pilot.Stop("不重复试验")
            used.append(stage)
        try:
            return await self.ask("协作员", INSTRUCTIONS[stage], packet)
        except BaseException:
            (ROOT/"STOP").touch()
            raise


class Personal(pilot.Client):
    """Explicit desktop opt-in plus per-task confirmation on the local origin."""
    source = "course-team"
    budget_class = Round
    browser_origin = f"http://127.0.0.1:{PORTS[1]}"
    personal = True

    def __init__(self, root, workspace, key, day):
        super().__init__(root, workspace, key)
        self.priced_date = day
        self.tls = ssl.create_default_context(cafile=certifi.where())

    def check_budget(self, rb):
        cfg = rb.load_budget_config()
        if (self.budget.root.parent != tutor.LIBRARY/"sessions"
                or not rb.budget_path().resolve().is_relative_to(tutor.LIBRARY)
                or not cfg.enabled or not rb.live_test_authorized()
                or (cfg.llm_max_calls, cfg.embedding_max_calls, cfg.live_max_calls) != (12, 0, 12)):
            raise pilot.Stop("个人协作配置不符")

    async def request(self, stage, packet):
        from deeptutor.services.cn_study.team_ai import INSTRUCTIONS
        if stage not in INSTRUCTIONS or set(packet) - {
                "question", "code", "sources", "required", "parents", "correct", "candidates"}:
            raise pilot.Stop("协作数据不符")
        try:
            return await self.ask("协作员", INSTRUCTIONS[stage], packet)
        except BaseException:
            (self.budget.root/"STOP").touch()
            raise


class Simulation:
    """Deterministic provider with a deliberately wrong first solution."""
    simulated = True

    def __init__(self):
        self.current = self.peak = 0

    async def request(self, stage, packet):
        self.current += 1
        self.peak = max(self.current, self.peak)
        await asyncio.sleep(.04)
        self.current -= 1
        if stage == "plan":
            return dict(tasks=[dict(role=r, after=["teacher"] if r == "practice" else [])
                               for r in packet["required"]])
        if stage == "review":
            return dict(reject=[] if packet["question"] == SECOND else ["solve"])
        if stage == "solve":
            return dict(values=[20 if packet["correct"] else 999])
        if stage == "research":
            return dict(sources=list(range(1, len(packet["sources"])+1)))
        if stage == "code":
            return dict(issue="xor", line=2)
        return dict(source=packet["sources"].index(BINARY)+1)


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true")
    group.add_argument("--trial", action="store_true")
    group.add_argument("--personal-ai", action="store_true")
    args = parser.parse_args()
    trial, check = args.trial, args.check
    credentials = None
    if trial:
        if ROOT.exists() or pilot.current_day() != DAY:
            raise pilot.Stop("本批已启动或不在核价日期内")
        credentials = pilot.prompt("北京百炼 · 两组模拟协作任务", batch="06-P",
                                   caps="qwen3.7-plus ≤ 12 次 · 不使用向量 · 最高 0.20 元")
    if args.personal_ai:
        from tkinter import messagebox
        day = pilot.current_day()
        if not messagebox.askyesno("个人课程协作", "仅限本人获准使用的材料。本次向北京百炼发送逐题勾选的"
                "问题、代码、教材片段和协作中间结果。请核实 qwen3.7-plus 每百万输入不超过 2 元、"
                "输出不超过 8 元。最多 12 次，预留 0.192 元，上限 0.20 元。确认授权？", default="no"):
            return
        credentials = pilot.prompt("个人课程协作 · 仍须逐题勾选", batch="个人学习",
                                   button="开启本次协作", caps="北京 qwen3.7-plus ≤ 12 次 · 最高 0.20 元")
    mode = "trial" if trial else "check" if check else "personal" if args.personal_ai else "offline"
    root = tutor.prepare(mode,
                         trial_root=ROOT, tag="06-P", embedding_limit=0, text_limit=12, priced_date=DAY)
    print("06-P", root, flush=True)
    budget = root if trial else None
    try:
        from deeptutor.services.cn_study import team_ai
        if trial or check:
            tutor.web.seed(root, term="06-P")
            previous.seed()
            (root/"cases.json").write_text(json.dumps([FIRST, SECOND, CODE]), encoding="utf8")
            if trial:
                from deeptutor.services.llm import request_budget as rb
                client = Trial(root, *credentials)
                client.check_budget(rb)
            else:
                client = Simulation()
            team_ai.provider = client
        elif args.personal_ai:
            from deeptutor.services.llm import request_budget as rb
            (root/"sessions").mkdir(exist_ok=True)
            budget = Path(mkdtemp(prefix="team-", dir=root/"sessions"))
            client = Personal(budget, *credentials, day=day)
            client.check_budget(rb)
            team_ai.provider = client
        tutor.web.serve(root, check or trial, False, batch="06-P", ports=PORTS,
                        trial=trial, browser_script=SCRIPT)
        if check:
            assert client.peak == 3
            print("模拟最大并发", client.peak)
    finally:
        if budget:
            (budget/"STOP").touch()
            print(Round(budget).summary())
        if "team_ai" in locals():
            team_ai.provider = None


if __name__ == "__main__":
    try:
        main()
    except pilot.Stop as exc:
        print(str(exc))
        raise SystemExit(2)
    except Exception as exc:
        print("本次验证中断", type(exc).__name__)
        raise SystemExit(3)
