"""Offline synthetic campus acceptance against a real loopback uvicorn server."""
import asyncio
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import time

import requests
from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect


@contextmanager
def server(app="deeptutor.api.main:app"):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    global base
    base = f"http://127.0.0.1:{port}"
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", app,
                             "--host", "127.0.0.1", "--port", str(port), "--no-access-log"])
    try:
        for _ in range(180):
            assert proc.poll() is None, "server exited"
            try:
                if requests.get(base + "/health/ready", timeout=3).ok:
                    break
            except requests.RequestException:
                pass
            time.sleep(0.5)
        else:
            raise TimeoutError("server")
        print("ready", proc.pid)
        yield
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=25)


def check(client, method, path, expected=(200,), **kwargs):
    response = client.request(method, base + path, timeout=20, **kwargs)
    print(method, path, response.status_code, flush=True)
    assert response.status_code in expected, (method, path, response.status_code, expected)
    return response


def login(name, password):
    client = requests.Session()
    res = check(client, "POST", "/api/auth/login", json=dict(username=name, password=password))
    client.headers["Authorization"] = "Bearer " + res.cookies["dt_token"]
    return client


def rejected(client):
    check(client, "GET", "/api/notebooks", (401,))
    assert not check(client, "GET", "/api/auth/status").json()["authenticated"]


def disconnected(client, mutate):
    with connect(base.replace("http:", "ws:") + "/ws", proxy=None,
                 additional_headers={"Cookie": "dt_token=" + client.headers["Authorization"][7:]}) as ws:
        with check(client, "GET", "/api/calendar/stream", stream=True) as stream:
            chunks = stream.iter_lines(chunk_size=1)
            assert next(chunks).startswith(b"id:")
            mutate()
            start = time.monotonic()
            try:
                ws.recv(timeout=6)
                raise AssertionError("unexpected frame")
            except ConnectionClosed:
                assert ws.close_code == 4001, ws.close_code
            assert not any(line.startswith(b"id:") for line in chunks)
            elapsed = time.monotonic() - start
            print("idle_ws=4001 sse=eof seconds", round(elapsed, 3))
            assert elapsed < 6
    rejected(client)


def resources(owner, other, name, other_name):
    from deeptutor.multi_user.identity import load_users
    from deeptutor.multi_user.paths import user_context
    from deeptutor.multi_user.context import user_from_token_payload
    from deeptutor.services.auth import TokenPayload
    from deeptutor.services.session import get_session_store
    from deeptutor.services.storage import get_attachment_store

    users = load_users()
    from scripts.r2_documents import document

    marker = name + "_private"
    samples = {ext: document("USER_" + name[-1].upper() + "_PRIVATE_R2", ext)
               for ext in ("pdf", "docx", "png")}
    forged = {"user_id": users[other_name]["id"]}
    denied = (403, 404)
    with user_context(user_from_token_payload(TokenPayload(name, "user", users[name]["id"]))):
        sid = asyncio.run(get_session_store().create_session(title=marker))["id"]
        for ext in ["pdf", "docx", "png"]:
            path = asyncio.run(get_attachment_store().put(
                session_id=sid, attachment_id="sample" + ext, filename="item." + ext,
                data=samples[ext]))
            assert check(owner, "GET", path).content == samples[ext]
            check(other, "GET", path, denied)
            check(other, "HEAD", path, denied)
    library = "/files/library/"
    for ext in ["pdf", "docx", "png"]:
        filename = marker + "." + ext
        data = samples[ext]
        row = check(owner, "POST", library, files={
            "filename": (None, filename), "file": (filename, data), "user_id": (None, forged["user_id"])
        }).json()
        item = library + row["id"]
        assert check(owner, "GET", item + "/download").content == data
        check(other, "GET", item, denied)
        check(other, "GET", item + "/download", denied)
        check(other, "DELETE", item, denied)
        assert marker not in check(other, "GET", library + "search?q=" + marker).text
        check(owner, "DELETE", item)
        check(other, "POST", item + "/restore", denied)
        check(owner, "POST", item + "/restore")
    path = "/api/sessions/" + sid
    check(other, "GET", path, denied)
    check(other, "PATCH", path, denied, json={"title": "changed"})
    check(other, "DELETE", path, denied)
    assert marker in check(owner, "GET", path).text
    nb = check(owner, "POST", "/api/notebooks", (200, 201), json={"name": marker, **forged}).json()
    path = "/api/notebooks/" + (nb.get("id") or nb["notebook"]["id"])
    check(other, "GET", path, denied)
    check(other, "PUT", path, denied, json={"name": "changed"})
    check(other, "DELETE", path, denied)
    assert marker in check(owner, "GET", path).text
    assert marker not in check(other, "GET", "/api/notebooks").text
    assert marker in check(owner, "GET", path + "/export").text
    check(other, "GET", path + "/export", denied)
    event = check(owner, "POST", "/api/calendar/events", (201,), json={
        "title": marker, "start": "2026-12-17T01:00:00Z", "end": "2026-12-17T02:00:00Z"})
    path = "/api/calendar/events/" + event.json()["event"]["id"]
    check(other, "PATCH", path, denied, json={"changes": {"title": "changed"}})
    check(other, "DELETE", path, denied)
    assert marker in check(owner, "GET", "/api/calendar/export.ics").text
    assert marker not in check(other, "GET", "/api/calendar/export.ics").text
    assert marker in check(owner, "GET", "/api/calendar/search?q=" + marker).text
    assert marker not in check(other, "GET", "/api/calendar/search?q=" + marker).text
    check(owner, "POST", "/api/task-board/cards", (422,), json={"title": marker, **forged})
    card = check(owner, "POST", "/api/task-board/cards", (201,), json={"title": marker})
    path = "/api/task-board/cards/" + card.json()["cards"][0]["id"]
    check(other, "PATCH", path, denied, json={"title": "changed"})
    check(other, "PATCH", path, denied, json={"archived": True})
    assert marker not in check(other, "GET", "/api/task-board").text
    assert marker in check(owner, "GET", "/api/task-board").text
    path = "/api/memory/doc/L2/chat"
    check(owner, "PUT", path, json={"content": marker, **forged})
    assert marker in check(owner, "GET", path).text
    assert marker not in check(other, "GET", path).text
    check(other, "POST", path + "/reset?user_id=" + users[name]["id"])
    assert marker in check(owner, "GET", path).text
    check(owner, "POST", "/api/knowledge-bases", (200, 201), data={"name": marker, **forged})
    path = "/api/knowledge-bases/" + marker
    check(other, "GET", path, denied)
    check(other, "POST", path + "/upload", denied, files={"files": ("fixture.txt", b"test")})
    check(other, "DELETE", path, denied)
    check(owner, "GET", path)


def main(home):
    assert __debug__
    os.environ.update(DEEPTUTOR_HOME=home, DEEPTUTOR_CAMPUS="1", CAMPUS_MODEL_STOP="1",
                      DEEPTUTOR_MODEL_RUNTIME_MODE="offline_test", CAMPUS_ORIGIN="https://campus.example",
                      DEEPTUTOR_IGNORE_PROCESS_ENV_OVERRIDES="1")
    password = secrets.token_urlsafe(24)
    new = secrets.token_urlsafe(24)
    subprocess.run([sys.executable, "-c",
                    "import getpass,sys; p=sys.stdin.read(); getpass.getpass=lambda _: p;"
                    "from scripts.campus_init import main; main()"], input=password, text=True, check=True)
    from deeptutor.multi_user import identity
    from scripts.campus_backup import build_backup
    from scripts.campus_restore import restore

    data = Path(home) / "data"
    assert data in identity.USERS_FILE.parents
    with server():
        admin = login("operator", password)
        def create(name):
            check(admin, "POST", "/api/auth/users", (201,), json={"username": name, "password": password})
            return login(name, password)

        a, b = create("student_a"), create("student_b")
        check(a, "GET", "/api/auth/users", (403,))
        resources(a, b, "student_a", "student_b")
        resources(b, a, "student_b", "student_a")
        old_id = identity.get_user("student_a")["id"]
        archive = build_backup(data, Path(home) / "out")
        disconnected(a, lambda: identity.set_disabled("student_a", True))
        disconnected(b, lambda: check(admin, "PUT", "/api/auth/users/student_b/password",
                                      json={"new_password": new}))
    with server():
        rejected(a)
        rejected(b)
        assert identity.set_disabled("student_a", False)
        rejected(a)
        fresh = login("student_a", password)
        assert "student_a_private" in check(fresh, "GET", "/api/notebooks").text
        changed = login("student_b", new)
        check(changed, "PUT", "/api/auth/profile/password",
              json={"current_password": new, "new_password": password})
        rejected(changed)
        check(admin, "PUT", "/api/auth/users/student_b/role", json={"role": "admin"})
        elevated = login("student_b", password)
        check(elevated, "GET", "/api/auth/users")
        disconnected(elevated, lambda: check(admin, "PUT", "/api/auth/users/student_b/role",
                                             json={"role": "user"}))
        disconnected(fresh, lambda: check(admin, "DELETE", "/api/auth/users/student_a"))
    assert restore(archive, data, True) == 0
    with server():
        for old in [a, b, fresh, changed, elevated]:
            rejected(old)
        assert identity.get_user("student_a") is None
        check(requests, "POST", "/api/auth/login", (401,),
              json={"username": "student_a", "password": password})
        reborn = create("student_a")
        assert identity.get_user("student_a")["id"] != old_id
        assert "student_a_private" not in check(reborn, "GET", "/api/notebooks").text
        assert "student_b_private" in check(login("student_b", password), "GET", "/api/notebooks").text
        rejected(fresh)
        print("R11 real HTTP, restart, restore, idle streams and re-registration verified")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions required")
    from deeptutor.utils.fs_paths import extended_path
    with tempfile.TemporaryDirectory(dir=extended_path(Path(".pytest_tmp").resolve())) as home:
        main(str(Path(".pytest_tmp", Path(home).name).resolve()))
