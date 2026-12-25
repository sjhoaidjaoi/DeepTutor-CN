"""Run the opt-in authenticated learning community on the loopback interface only."""

import argparse
import os
from pathlib import Path
import socket
import subprocess
import tempfile
from threading import Thread
import time

PROJECT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"
DIST = ".next-cn07-community"


def start(check):
    api_port, port = (19053, 19054) if check else (19051, 19052)
    for number in (api_port, port):
        with socket.socket() as probe:
            probe.bind((HOST, number))
    if check:
        base = PROJECT / ".pytest_tmp"
        base.mkdir(exist_ok=True)
        root = Path(tempfile.mkdtemp(prefix="community-", dir=base))
    else:
        root = PROJECT / "data/student-community-07"
    if root.resolve() != root:
        raise RuntimeError("体验目录不能指向其他位置")
    temp = root / "temp"
    temp.mkdir(parents=True, exist_ok=True)
    origin = f"http://{HOST}:{port}"
    api = f"http://{HOST}:{api_port}"
    for name in tuple(os.environ):
        if name.endswith(("_API_KEY","_ACCESS_TOKEN")) or name.startswith(("POCKETBASE_", "DEEPTUTOR_CN_","AUTH_")):
            os.environ.pop(name)
    os.environ.update(
        DEEPTUTOR_HOME=str(root), AUTH_ENABLED="true", DEEPTUTOR_AUTH_ENABLED="true",
        NEXT_PUBLIC_AUTH_ENABLED="true", DEEPTUTOR_CN_COMMUNITY_ORIGIN=origin,
        DEEPTUTOR_CN_STUDY="1", NEXT_PUBLIC_CN_CHAT_HOME="1", NEXT_PUBLIC_CN_HOME="1",
        NEXT_PUBLIC_CN_COMMUNITY="1", NEXT_PUBLIC_CN_DIALOG="1", CORS_ORIGINS=origin,
        DEEPTUTOR_MODEL_RUNTIME_MODE="offline_test", CAMPUS_MODEL_STOP="1",
        DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED="0", DEEPTUTOR_REGRESSION_MODE="OFFLINE",
        DEEPTUTOR_NEXT_DIST_DIR=DIST, NO_PROXY="127.0.0.1,localhost,::1",
        NEXT_TELEMETRY_DISABLED="1", LITELLM_LOCAL_MODEL_COST_MAP="True",
        TEMP=str(temp), TMP=str(temp), TMPDIR=str(temp),
    )
    import uvicorn
    from deeptutor.multi_user.campus import campus
    from deeptutor.multi_user.identity import USERS_FILE
    from deeptutor.services import auth
    from deeptutor.services.path_service import get_path_service

    if (campus() or not auth.AUTH_ENABLED or auth.POCKETBASE_ENABLED or
            not USERS_FILE.resolve().is_relative_to(root) or
            not get_path_service().workspace_root.is_relative_to(root)):
        raise RuntimeError("未启用隔离的本机账号，停止启动")
    app = uvicorn.Server(uvicorn.Config("deeptutor.api.main:app", host=HOST, port=api_port,
                                        access_log=False, log_level="error"))
    thread = Thread(target=app.run, daemon=True)
    thread.start()
    try:
        until = time.monotonic() + 120
        while not app.started:
            if not thread.is_alive() or time.monotonic() > until:
                raise RuntimeError("社区服务未正常启动")
            time.sleep(0.25)
        print("社区接口就绪", api)
        script = PROJECT / "web" / DIST / "standalone/server.js"
        if not script.exists():
            raise RuntimeError("请先构建社区前端")
        env = os.environ | dict(HOSTNAME=HOST, PORT=str(port), DEEPTUTOR_API_BASE_URL=api,
                                NEXT_PUBLIC_API_BASE=api, BACKEND_PORT=str(api_port))
        with (root / "frontend.log").open("wb") as log:
            front = subprocess.Popen(["node", str(script)], cwd=PROJECT / "web", env=env,
                                     stdout=log, stderr=log,
                                     creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            try:
                print("学习社区", origin + "/login")
                while thread.is_alive() and front.poll() is None:
                    time.sleep(0.75)
            finally:
                if front.poll() is None:
                    front.terminate()
                    front.wait(timeout=10)
    finally:
        app.should_exit = True
        thread.join(timeout=12)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="fresh private data, ports 19053/19054")
    try:
        start(parser.parse_args().check)
    except KeyboardInterrupt:
        pass
