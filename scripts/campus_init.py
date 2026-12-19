"""Provision an empty campus home offline. Never overwrite existing data."""
import getpass
import json
import os
from pathlib import Path
import sys


def main():
    home = Path(os.environ["DEEPTUTOR_HOME"]).resolve()
    password = getpass.getpass("New campus administrator password (16-72 bytes): ")
    if (not 16 <= len(password.encode()) <= 72 or len(set(password)) < 8
            or password != getpass.getpass("Repeat: ")):
        raise SystemExit("Invalid password or confirmation")
    os.umask(0o077)
    (home / "data").mkdir(parents=True, exist_ok=False)
    settings = home / "data/user/settings"
    settings.mkdir(parents=True)
    for name, value in {
        "auth": dict(enabled=True, cookie_secure=True, token_expire_hours=8),
        "integrations": {},
        "system": dict(backend_port=8001, frontend_port=3782),
        "model_budget": dict(enabled=True, precision="exact_network", global_max_calls=500),
    }.items():
        (settings / (name + ".json")).write_text(json.dumps(value), encoding="utf8")
    os.environ.update(DEEPTUTOR_CAMPUS="1", DEEPTUTOR_IGNORE_PROCESS_ENV_OVERRIDES="1")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from deeptutor.multi_user import identity, revocation, campus
    from deeptutor.services.auth import hash_password

    if home not in identity.USERS_FILE.parents:
        raise RuntimeError("Unexpected runtime home")
    revocation.initialize()
    identity.publish(identity.USERS_FILE, {})
    identity.save_user("operator", hash_password(password), role="admin")
    campus.validate()


if __name__ == "__main__":
    main()
