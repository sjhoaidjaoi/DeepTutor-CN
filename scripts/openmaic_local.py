"""Run the separate OpenMAIC checkout with its bundled personal database."""
import argparse
import json
import os
from pathlib import Path
import subprocess


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("checkout", type=Path)
    args = parser.parse_args()
    if (os.getenv("CAMPUS_MODEL_STOP") == "1"
            or os.getenv("DEEPTUTOR_MODEL_RUNTIME_MODE") == "offline_test"
            or os.getenv("DEEPTUTOR_REGRESSION_MODE") == "OFFLINE"):
        parser.error("当前会话已禁用模型服务")
    root = args.checkout.resolve()
    package = json.loads((root / "package.json").read_text(encoding="utf-8"))
    if package["name"] != "openmaic" or package["version"] != "1.7.0":
        parser.error("需要 OpenMAIC 1.7.0")
    if not (root / "node_modules/next").is_dir():
        parser.error("请先在 OpenMAIC 目录执行 pnpm install --frozen-lockfile")
    if any((root / f).exists() for f in (".env", ".env.local", ".env.development", ".env.development.local")):
        parser.error("请使用独立的 OpenMAIC 目录，避免加载其他部署的配置")
    keep = {"PATH", "PATHEXT", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC",
            "TEMP", "TMP", "HOME", "USERPROFILE", "LOCALAPPDATA", "APPDATA",
            "PROGRAMFILES", "PROGRAMFILES(X86)", "PROGRAMDATA", "USERNAME",
            "USERDOMAIN", "COMPUTERNAME", "NUMBER_OF_PROCESSORS", "LANG"}
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update(OPENMAIC_CONFIG=str(Path(__file__).with_name("openmaic-local.yml").resolve()),
               ALLOWED_FRAME_ANCESTORS="http://127.0.0.1:19066",
               NEXT_TELEMETRY_DISABLED="1", OWNER_SINGLE_USER="true",
               PARALLEL_SCENE_CONCURRENCY="1")
    raise SystemExit(subprocess.call(
        ["node", "launcher/next.mjs", "dev", "--port", "19069"], cwd=root, env=env))


if __name__ == "__main__":
    main()
