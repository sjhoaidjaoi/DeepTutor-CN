"""Synthetic offline campus smoke test. Uses only a temporary home and loopback."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

import requests

ROOT = Path(__file__).resolve().parents[1]
BASE = "http://127.0.0.1:18749"


def start(env):
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "deeptutor.api.main:app",
                             "--host", "127.0.0.1", "--port", "18749", "--no-access-log"],
                            cwd=ROOT, env=env)
    for _ in range(120):
        if proc.poll() is not None:
            raise RuntimeError("Startup failed")
        try:
            if requests.get(BASE + "/health/ready", timeout=2).ok:
                return proc
        except requests.RequestException:
            pass
        time.sleep(0.5)
    stop(proc)
    raise TimeoutError("Readiness timeout")


def stop(proc):
    proc.terminate()
    proc.wait(timeout=30)


def main():
    if not __debug__:
        raise RuntimeError("Assertions required")
    temp_root = ROOT / ".pytest_tmp"
    temp_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temp_root) as home:
        secret = secrets.token_urlsafe(24)
        env = dict(os.environ, DEEPTUTOR_HOME=home, DEEPTUTOR_CAMPUS="1",
                   CAMPUS_ORIGIN="https://campus.example", CAMPUS_MODEL_STOP="1",
                   DEEPTUTOR_MODEL_RUNTIME_MODE="offline_test",
                   DEEPTUTOR_IGNORE_PROCESS_ENV_OVERRIDES="1")
        # Inject a random credential via stdin, never command arguments.
        subprocess.run([sys.executable, "-c",
                        "import getpass,sys; p=sys.stdin.read(); getpass.getpass=lambda _: p;"
                        "from scripts.campus_init import main; main()"],
                       cwd=ROOT, env=env, input=secret, text=True, check=True)
        def login(name):
            client = requests.Session()
            res = client.post(BASE + "/api/auth/login",
                              json=dict(username=name, password=secret), timeout=30)
            assert res.ok, res.status_code
            cookie = res.headers["set-cookie"].lower()
            assert all(attr in cookie for attr in ["secure", "httponly", "samesite=strict"])
            # Simulate the authenticated proxy hop on this isolated HTTP socket.
            client.headers["Authorization"] = "Bearer " + res.cookies["dt_token"]
            return client

        proc = start(env)
        try:
            admin = login("operator")
            assert requests.post(BASE + "/api/auth/register",
                                 json=dict(username="tester", password=secret), timeout=10).status_code == 403
            names = ["student" + str(i) for i in range(5)]
            for name in names:
                assert admin.post(BASE + "/api/auth/users",
                                  json=dict(username=name, password=secret), timeout=30).status_code == 201
            def create(name):
                before = time.monotonic()
                client = login(name)
                nb = client.post(BASE + "/api/notebooks", json={"name": name}, timeout=10)
                assert nb.ok
                key = nb.json().get("id") or nb.json()["notebook"]["id"]
                assert client.put(BASE + "/api/notebooks/" + key,
                                  json={"name": name + "edited"}, timeout=10).ok
                event = client.post(BASE + "/api/calendar/events", json=dict(
                    title=name, start="2026-12-16T01:00:00Z", end="2026-12-16T02:00:00Z"), timeout=15)
                assert event.status_code == 201
                eid = event.json()["event"]["id"]
                assert client.patch(BASE + "/api/calendar/events/" + eid,
                                    json={"changes": {"title": name + "edited"}}, timeout=10).ok
                board = client.post(BASE + "/api/task-board/cards", json={"title": name}, timeout=10)
                assert board.status_code == 201
                card = board.json()["cards"][0]["id"]
                assert client.patch(BASE + "/api/task-board/cards/" + card,
                                    json={"title": name + "edited"}, timeout=10).ok
                return client, key, eid, card, round(time.monotonic() - before, 3)
            with ThreadPoolExecutor(5) as pool:
                results = list(pool.map(create, names))
            print(json.dumps({"users": len(results), "seconds": [row[-1] for row in results]}))
        finally:
            stop(proc)
        proc = start(env)
        try:
            for name, (client, key, eid, card, _) in zip(names, results):
                for path in ("/api/notebooks", "/api/task-board", "/api/calendar/export.ics"):
                    res = client.get(BASE + path, timeout=20)
                    assert res.ok and name + "edited" in res.text, (path, res.status_code)
                    assert all(other not in res.text for other in names if other != name)
                for path in ("/api/notebooks/" + key, "/api/calendar/events/" + eid):
                    assert client.delete(BASE + path, timeout=10).ok
                assert client.patch(BASE + "/api/task-board/cards/" + card,
                                    json={"archived": True}, timeout=10).ok
            assert admin.delete(BASE + "/api/auth/users/" + names[0], timeout=10).ok
            assert results[0][0].get(BASE + "/api/notebooks", timeout=10).status_code == 401
            print("Restart, owner isolation, cleanup and deletion verified")
        finally:
            stop(proc)


if __name__ == "__main__":
    main()
