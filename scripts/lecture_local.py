"""Launch the local ForkLearn browser module beside the existing study workspace."""
import argparse
import os
import socket
import sys
from pathlib import Path
import threading
import time
import webbrowser
from urllib.request import build_opener, ProxyHandler

from scripts import cn_study_precision as study
from scripts.reader_local import prepare

DIST = ".next-cn34-research"
URL = "http://127.0.0.1:19066/learning/practice?dt_workspace=#closebook"


def catalog_path(project: Path) -> Path:
    """Respect an explicit private catalog and the existing installation layout."""
    configured = os.getenv("DEEPTUTOR_CN_CATALOG_PATH")
    if configured:
        return Path(configured).resolve()
    relative = Path("data/user/settings/model_catalog.json")
    original = project.parent.parent / relative
    local = project / relative
    return original if original.is_file() or not local.is_file() else local


def open_when_ready(url=URL):
    opener = build_opener(ProxyHandler({}))
    for _ in range(60):
        time.sleep(1)
        try:
            with opener.open(url, timeout=2) as response:
                if response.status == 200:
                    webbrowser.open(url)
                    return
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--classroom", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--verify-reader", action="store_true")
    parser.add_argument("--general-ai", action="store_true",
                        help="Enable the main model catalog alongside the isolated course model")
    args = parser.parse_args()
    dist = DIST
    url = URL
    if args.classroom and not args.verify_reader:
        dist = ".next-cn-maic"
        url = URL.replace("#closebook", "#classroom")
        os.environ["DEEPTUTOR_CN_CLASSROOM"] = "1"
    ports = (19063, 19064) if args.verify_reader else (19065, 19066)
    companion = 19068 if args.verify_reader else 19067
    for port in (*ports, companion):
        with socket.socket() as probe:
            if os.name == "posix":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            probe.bind(("127.0.0.1", port))
    os.environ.update(DEEPTUTOR_CN_SKIP_OPEN="1", NEXT_PUBLIC_CN_CHAT_HOME="1",
                      DEEPTUTOR_CN_LIVE_STUDY="1", DEEPTUTOR_CN_EXTRACT="1", DEEPTUTOR_CN_CET_INDEX="1",
                      NEXT_PUBLIC_CN_HOME="1", DEEPTUTOR_NEXT_DIST_DIR=dist)
    model_stopped = (os.getenv("CAMPUS_MODEL_STOP") == "1"
                     or os.getenv("DEEPTUTOR_MODEL_RUNTIME_MODE") == "offline_test"
                     or os.getenv("DEEPTUTOR_REGRESSION_MODE") == "OFFLINE")
    # Like the separate lecture adapter, take the caller's policy before prepare()
    # switches the main study process to its isolated offline profile.
    if args.classroom and not args.verify_reader:
        os.environ["DEEPTUTOR_CN_CLASSROOM_LOCAL_MODEL"] = "0" if model_stopped else "1"
    library = None if args.verify_reader else study.tutor.PROJECT / "data" / "student-reader-13"
    if not args.verify_reader:
        os.environ["DEEPTUTOR_LOCAL_CAMPUS"] = f"http://127.0.0.1:{ports[1]}"
    if args.general_ai and not args.verify_reader and not model_stopped:
        root = study.tutor.prepare("workspace", personal_root=library)
    else:
        root = study.tutor.prepare("check", tag="lecture14", offline_root=library)
    study.tutor.web.seed(root, term="研读" if library else "课程")
    if not (root/"reader-seeded").exists():
        prepare()
        (root/"reader-seeded").touch()
    import subprocess
    app = study.tutor.PROJECT / "third_party" / "forklearn"
    home = root / "forklearn"
    home.mkdir(exist_ok=True)
    # Only pass the environment needed to locate Windows tools and temporary files.
    env = {k:v for k,v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "PATH", "PATHEXT",
        "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMW6432", "LANG", "SYSTEMDRIVE"}}
    env.update(FORKLEARN_HOME=str(home), HOME=str(home), USERPROFILE=str(home),
               APPDATA=str(home), LOCALAPPDATA=str(home))
    # The course model runs in a separate Python process. No credentials go to
    # the browser or the companion's Node environment. Verification stays offline.
    if not args.verify_reader and not model_stopped:
        env.update(LECTURE_PYTHON=sys.executable, PYTHONUTF8="1",
                   DEEPTUTOR_CN_LECTURE_USAGE_ONLY="1",
                   PYTHONPATH=os.environ.get("PYTHONPATH", ""),
                   DEEPTUTOR_HOME=str(root/"lecture-model"),
                   DEEPTUTOR_CN_CATALOG_PATH=str(catalog_path(study.tutor.PROJECT)))
        from deeptutor.services.cn_study import photo_qa
        from scripts.photo_model import PhotoModel
        photo_qa.provider = PhotoModel(env, f"http://127.0.0.1:{ports[1]}")
    child = subprocess.Popen(["node", "embedded.cjs", str(companion)], cwd=app, env=env,
                             stdin=subprocess.PIPE, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    try:
        opener = build_opener(ProxyHandler({}))
        for _ in range(100):
            if child.poll() is not None:
                raise RuntimeError("ForkLearn 启动失败，请检查依赖和端口")
            try:
                with opener.open(f"http://127.0.0.1:{companion}/", timeout=2) as response:
                    if b"ForkLearn" in response.read(1024):
                        break
            except OSError:
                time.sleep(.1)
        else:
            raise RuntimeError("ForkLearn 服务没有就绪")
        if not args.quiet and not args.verify_reader:
            threading.Thread(target=open_when_ready, args=(url,), daemon=True).start()
        print("课件精讲 · ForkLearn", root, flush=True)
        study.tutor.web.serve(root, args.verify_reader, False, batch="06-X", ports=ports, dist_dir=dist,
            browser_script=study.tutor.PROJECT / "web/tests/e2e/forklearn.cjs")
    finally:
        child.stdin.close()
        study.tutor.web.stop(child)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
