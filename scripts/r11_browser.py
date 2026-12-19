"""Headless Edge, real Next standalone and FastAPI, loopback only."""
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time

import requests

from scripts import r11_acceptance as probe


def main(home):
    os.environ.update(DEEPTUTOR_HOME=home, DEEPTUTOR_CAMPUS="1", CAMPUS_MODEL_STOP="1",
                      DEEPTUTOR_MODEL_RUNTIME_MODE="offline_test", CAMPUS_ORIGIN="https://campus.example",
                      DEEPTUTOR_IGNORE_PROCESS_ENV_OVERRIDES="1")
    pwd = secrets.token_urlsafe(24)
    subprocess.run([sys.executable, "-c",
                    "import getpass,sys; p=sys.stdin.read(); getpass.getpass=lambda _: p;"
                    "from scripts.campus_init import main; main()"], input=pwd, text=True, check=True)
    from deeptutor.multi_user import identity

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    site = f"http://127.0.0.1:{port}"
    with probe.server():
        env = dict(os.environ, DEEPTUTOR_AUTH_ENABLED="true", DEEPTUTOR_API_BASE_URL=probe.base,
                   PORT=str(port), HOSTNAME="127.0.0.1")
        web = subprocess.Popen(["node", ".next/standalone/server.js"], cwd="web", env=env)
        try:
            for _ in range(60):
                try:
                    if requests.get(site + "/login", timeout=3).ok:
                        break
                except requests.RequestException:
                    time.sleep(0.5)
            else:
                raise TimeoutError("Next")
            with subprocess.Popen(["node", "tests/e2e/r11-login.mjs"], cwd="web", env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as pw:
                pw.stdin.write(json.dumps({"site": site, "password": pwd}))
                pw.stdin.close()
                for line in pw.stdout:
                    print(line.strip())
                    if line.startswith("Playwright Edge login"):
                        assert identity.set_disabled("operator", True)
                assert pw.wait() == 0
        finally:
            web.terminate()
            web.wait(timeout=20)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=".pytest_tmp") as tmp:
        main(os.path.abspath(tmp))
