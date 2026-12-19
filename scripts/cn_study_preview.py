"""Review the completed 06-G synthetic experiment locally. No live client or key."""
from __future__ import annotations

from argparse import ArgumentParser
from contextlib import ExitStack
from hashlib import sha256
import os
from pathlib import Path
import socket
import subprocess
from subprocess import Popen, run
import sys
from tempfile import mkdtemp
from time import monotonic, sleep
from urllib.request import ProxyHandler, build_opener

PROJECT = Path(__file__).resolve().parents[1]
RESULT = PROJECT / "artifacts/web-06g/live/final.json"
EXPECTED = "360b30b525a9a4d3fc0ad92b73c259b75b6707f9f2f0ed9311bb9827f9706038"
HOST = "127.0.0.1"
API, WEB = 18831, 18832
ORIGIN = f"http://{HOST}:{WEB}"
FRONT = PROJECT / "web/.next-cn06g-final/standalone/server.js"


def isolate():
    if sha256(RESULT.read_bytes()).hexdigest() != EXPECTED:
        raise RuntimeError("06-G 验证结果校验失败")
    parent = PROJECT / ".pytest_tmp"
    parent.mkdir(exist_ok=True)
    root = Path(mkdtemp(prefix="cn06g-review-", dir=parent))
    os.environ.update(DEEPTUTOR_HOME=str(root), LITELLM_LOCAL_MODEL_COST_MAP="True",
                      DEEPTUTOR_CN_PILOT_FILE=str(RESULT), DEEPTUTOR_CN_PILOT_SHA256=EXPECTED,
                      DEEPTUTOR_CN_STUDY="1", DEEPTUTOR_MODEL_RUNTIME_MODE="offline_test",
                      DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED="0", CAMPUS_MODEL_STOP="1",
                      DEEPTUTOR_REGRESSION_MODE="OFFLINE", LIVE_MODEL_AUTHORIZATION="PENDING",
                      NEXT_TELEMETRY_DISABLED="1", NO_PROXY="127.0.0.1,localhost,::1",
                      PRODUCTION_AUTO_ROUTING_ALLOWED="False")
    return root


def seed(root):
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.multi_user.knowledge_access import current_kb_manager
    from deeptutor.services.cn_study import pilot, sources, workflow
    from deeptutor.services.cn_study.store import DoubtStore
    from deeptutor.services.path_service import get_path_service
    from deeptutor.services.setup.init import init_user_directories
    from deeptutor.services.workspace.context import current_workspace_id

    user = get_current_user()
    home = get_path_service().get_user_root()
    kb = current_kb_manager()
    if not all(path.resolve().is_relative_to(root) for path in (home, kb.base_dir)):
        raise RuntimeError("隔离检查失败")
    init_user_directories()
    store = DoubtStore(home, user.id, user.generation, current_workspace_id())
    name = "06G-DS"
    raw = kb.base_dir / name / "raw"
    raw.mkdir(parents=True)
    kb.register_knowledge_base(name)
    key, = [k for k, label in sources.libraries().items() if label == name]
    course = store.course_change("", 0, "create", dict(course="数据结构 · 模拟课程", term="06-G"))
    for i, (focus, passage) in enumerate(pilot.PASSAGES.items(), 1):
        filename = f"{i:02d}-" + {"pop":"空栈", "mixed":"交替操作", "full":"容量",
                                "beyond":"超上界", "empty":"空数组", "duplicates":"重复值"}[focus] + ".md"
        (raw / filename).write_text(passage, encoding="utf8")
        info = sources.inspect(key, filename, 1)
        store.course_change(course, i, "link", dict(doubt_id="", kb=key, filename=filename,
                                                   page=1, digest=info["digest"]))
    if len(workflow.latest(store, course, include_samples=True)["suggestions"]) != 8:
        raise RuntimeError("课程回放校验失败")


def terminate(child):
    if child.poll() is None:
        child.terminate()
        child.wait(timeout=10)


def main():
    parser = ArgumentParser()
    parser.add_argument("--check", action="store_true", help="仅运行浏览器验收")
    args = parser.parse_args()
    if not FRONT.is_file():
        raise SystemExit("请先在 web 构建 .next-cn06g-final")
    for port in (API, WEB):
        with socket.socket() as sock:
            sock.bind((HOST, port))
    root = isolate()
    seed(root)
    print(f"本地模拟课程目录 {root}", flush=True)
    with ExitStack() as stack:
        log = stack.enter_context((root / "preview.log").open("wb"))
        def launch(command, cwd, **env):
            child = Popen(command, cwd=cwd, env=os.environ | env, stdout=log, stderr=log,
                          creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            stack.callback(terminate, child)
            return child
        backend = launch([sys.executable, "-m", "uvicorn", "deeptutor.api.main:app",
                          "--host", HOST, "--port", str(API), "--no-access-log"], PROJECT)
        address = f"http://{HOST}:{API}"
        frontend = launch(["node", str(FRONT)], PROJECT / "web", PORT=str(WEB), HOSTNAME=HOST,
                          DEEPTUTOR_API_BASE_URL=address, NEXT_PUBLIC_API_BASE=address,
                          BACKEND_PORT=str(API))
        opener = build_opener(ProxyHandler({}))
        deadline = monotonic()+90
        while monotonic() < deadline:
            if backend.poll() is not None or frontend.poll() is not None:
                raise RuntimeError("启动失败，详见隔离目录 preview.log")
            try:
                with opener.open(ORIGIN+"/api/question-notebook/practice/cn/v1/courses", timeout=2) as r:
                    if b"06G-DS" in r.read():
                        break
            except OSError:
                pass
            sleep(1)
        else:
            raise RuntimeError("课程服务未就绪")
        url = ORIGIN + "/learning/practice"
        if args.check:
            script = PROJECT / "docs/agent/evidence/web-06g-1218/preview.cjs"
            run(["node", str(script), url], cwd=PROJECT, check=True, timeout=220)
        else:
            import webbrowser
            print(f"{url}  点击「课程资料与复习」，展开「模拟课程自测」。按 Ctrl+C 退出。")
            webbrowser.open(url)
            try:
                while backend.poll() is None and frontend.poll() is None:
                    sleep(1)
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
