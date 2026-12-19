"""Headless Edge, real Next standalone and FastAPI, loopback only."""
import json
from pathlib import Path
from scripts.r2_documents import document
import base64
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time

import requests

from scripts import r11_acceptance as probe


def certificate():
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from datetime import datetime, timedelta, timezone
    from ipaddress import ip_address

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ip_address("127.0.0.1"))]),
                           critical=False).sign(key, hashes.SHA256()))
    pem = serialization.Encoding.PEM
    return {"cert": cert.public_bytes(pem).decode(),
            "key": key.private_bytes(pem, serialization.PrivateFormat.PKCS8,
                                     serialization.NoEncryption()).decode()}


def main(home):
    os.environ.update(DEEPTUTOR_HOME=home, DEEPTUTOR_CAMPUS="1", CAMPUS_MODEL_STOP="1",
                      DEEPTUTOR_MODEL_RUNTIME_MODE="offline_test", CAMPUS_ORIGIN="https://campus.example",
                      DEEPTUTOR_IGNORE_PROCESS_ENV_OVERRIDES="1")
    pwd = secrets.token_urlsafe(24)
    subprocess.run([sys.executable, "-c",
                    "import getpass,sys; p=sys.stdin.read(); getpass.getpass=lambda _: p;"
                    "from scripts.campus_init import main; main()"], input=pwd, text=True, check=True)
    catalog = {"version": 1, "services": {"llm": {
        "active_profile_id": "r2", "active_model_id": "local",
        "profiles": [{"id": "r2", "name": "Offline", "binding": "openai",
                      "base_url": "http://127.0.0.1:1/v1", "api_key": "fixture",
                      "api_format": "openai_chat",
                      "models": [{"id": "local", "name": "Offline", "model": "offline"}]}]}}}
    (Path(home) / "data/user/settings/model_catalog.json").write_text(json.dumps(catalog))
    from deeptutor.multi_user import identity, grants

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    site = f"http://127.0.0.1:{port}"
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        origin = f"https://127.0.0.1:{sock.getsockname()[1]}"
    os.environ["CAMPUS_ORIGIN"] = origin
    os.environ["R2_LOOPBACK_FIXTURE"] = "1"
    os.environ["R2_RESUME_PATH"] = str(Path(home) / "resume")
    with probe.server("scripts.r2_fixture:app"):
        admin = probe.login("operator", pwd)
        initial = secrets.token_urlsafe(24)
        for name in ("alice", "bob"):
            probe.check(admin, "POST", "/api/auth/users", (201,),
                        json={"username": name, "password": initial})
            probe.check(probe.login(name, initial), "PUT", "/api/auth/profile/password",
                        json={"current_password": initial, "new_password": pwd})
            uid = identity.get_user(name)["id"]
            grant = grants.load_grant(uid)
            grant["models"] = {"llm": [{"profile_id": "r2", "model_ids": ["local"]}]}
            grants.save_grant(uid, grant)
        samples = {ext: base64.b64encode(document("USER_A_PRIVATE_R2", ext)).decode()
                   for ext in ("pdf", "docx")}
        bob_samples = {ext: base64.b64encode(document("USER_B_PRIVATE_R2", ext)).decode()
                       for ext in ("pdf", "docx")}
        dist = Path(os.getenv("R2_DIST", ".next"))

        env = dict(os.environ, DEEPTUTOR_AUTH_ENABLED="true", DEEPTUTOR_API_BASE_URL=probe.base,
                   PORT=str(port), HOSTNAME="127.0.0.1")
        web = subprocess.Popen(["node", str(dist / "standalone/server.js")], cwd="web", env=env)
        try:
            for _ in range(60):
                try:
                    if requests.get(site + "/login", timeout=3).ok:
                        break
                except requests.RequestException:
                    time.sleep(0.5)
            else:
                raise TimeoutError("Next")
            with subprocess.Popen(["node", "tests/e2e/r2-campus.mjs"], cwd="web", env=env,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf8") as pw:
                pw.stdin.write(json.dumps({"site": origin, "password": pwd, "samples": samples, "bobSamples": bob_samples,
                                           "tls": certificate(), "port": port,
                                           "backend": int(probe.base.rsplit(":", 1)[1])}))
                pw.stdin.close()
                for line in pw.stdout:
                    print(line.strip(), flush=True)
                    if line.startswith("R2 revoke"):
                        assert identity.set_disabled("alice", True)
                assert pw.wait() == 0
                from deeptutor.multi_user.paths import user_context
                from deeptutor.multi_user.campus import job_identity
                from deeptutor.services.llm.request_budget import request_records_readonly

                with user_context(job_identity(identity.get_user("bob")["id"])):
                    assert request_records_readonly() == []
                print("PASS offline Bob budget events = 0")
        finally:
            web.terminate()
            web.wait(timeout=20)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=".pytest_tmp") as tmp:
        main(os.path.abspath(tmp))
