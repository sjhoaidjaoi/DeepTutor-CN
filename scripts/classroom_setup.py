"""Windows classroom prerequisites. Keep installs out of tracked source paths."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, ProxyHandler

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / ".local" / "classroom"
WEB = ROOT / "web"
FORK = ROOT / "third_party" / "forklearn"
DIST = ".next-cn-maic"
PYTHON = ROOT / ".venv/Scripts/python.exe"
UPSTREAM = "https://github.com/THU-MAIC/OpenMAIC.git"
REV = "cc4d97758a5bfe6b3021412c41c4218f9a362637"
ORIGIN = "http://127.0.0.1:19069"
CLASSROOM = "http://127.0.0.1:19066/learning/practice?dt_workspace=#classroom"
PORTS = (19065, 19066, 19067, 19069)
MODEL = "qwen2.5:1.5b"


def run(*args, cwd=ROOT, capture=False, **kwargs):
    result = subprocess.run(args, cwd=cwd, check=True, text=True, encoding="utf8",
                            errors="replace", stdout=subprocess.PIPE if capture else None,
                            **kwargs)
    return (result.stdout or "").strip()


def revision(path):
    try:
        return run("git", "rev-parse", "HEAD", cwd=path, capture=True)
    except (OSError, subprocess.CalledProcessError):
        return ""


def download(dest):
    if dest.exists():
        if revision(dest) != REV:
            raise RuntimeError(f"OpenMAIC 目录版本不符，已保留原目录 {dest}")
        return
    print("首次下载 OpenMAIC 1.7.0，约 100 MB…", flush=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix="fetch-", dir=dest.parent))
    try:
        run("git", "init", "--quiet", cwd=stage)
        run("git", "fetch", "--depth=1", "--no-tags", UPSTREAM, REV, cwd=stage)
        run("git", "-c", "core.longpaths=true", "checkout", "--detach", REV, cwd=stage)
        if revision(stage) != REV:
            raise RuntimeError("下载版本不匹配")
        stage.rename(dest)
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError(f"下载 OpenMAIC 失败。请检查 GitHub 连接和磁盘空间后重试。临时目录 {stage}") from exc


def checkout():
    override = STATE / "engine-path.txt"
    if override.is_file():
        dest = Path(override.read_text(encoding="utf-8-sig").strip()).resolve()
        if not dest.is_dir() or revision(dest) != REV:
            raise RuntimeError(f"请核对 {override}，需要 OpenMAIC {REV[:7]}")
    else:
        dest = Path(os.environ["LOCALAPPDATA"]) / "Zhiling" / ("maic-" + REV[:7])
        download(dest)
    if any((dest / name).exists() for name in (".env", ".env.local", ".env.development",
                                               ".env.development.local")):
        raise RuntimeError("请使用没有其他部署配置的 OpenMAIC 目录。")
    return dest

def fingerprint(paths):
    digest = sha256()
    for path in sorted(paths):
        digest.update(str(path).encode())
        digest.update(b"\0")
        digest.update(sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def saved(stamp):
    return stamp.read_text(encoding="utf8").strip() if stamp.exists() else ""


def remember(stamp, value):
    stamp.parent.mkdir(exist_ok=True, parents=True)
    stamp.write_text(value, encoding="utf8")


def python_deps():
    stamp = STATE / "python"
    modules = [f"requirements/modules/{name}.txt" for name in ("server", "parsing", "calendar")]
    key = fingerprint([ROOT / "pyproject.toml", ROOT / "requirements/core.txt",
                       *(ROOT / path for path in modules)])
    new = not PYTHON.is_file()
    if new:
        if (ROOT / ".venv").exists():
            raise RuntimeError("现有 .venv 不完整，请检查虚拟环境。")
        run(sys.executable, "-m", "venv", ".venv")
    probe = ("import deeptutor, fastapi, uvicorn, pymupdf, httpx, PIL, jwt, pptx, "
             "multipart, psutil, dateutil.rrule, croniter; from scripts import lecture_local")
    if (new or saved(stamp) not in ("", key) or
            subprocess.call([PYTHON, "-c", probe], cwd=ROOT, stderr=subprocess.DEVNULL)):
        print("安装知翎后台、日历和教材解析依赖…", flush=True)
        run(PYTHON, "-m", "pip", "install", "--disable-pip-version-check",
            *(arg for path in modules for arg in ("-r", path)),
            "PyJWT[crypto]>=2.8.0,<3.0.0")
        run(PYTHON, "-m", "pip", "install", "-e", ".", "--no-deps")
        run(PYTHON, "-c", probe)
    remember(stamp, key)


def npm_deps(path, fork=False):
    stamp = STATE / (path.name + ".stamp")
    key = fingerprint([path / "package-lock.json", path / "package.json"])
    packages = json.loads((path / "package.json").read_text(encoding="utf8"))
    required = set(packages["dependencies"])
    if not fork:
        required.update(packages.get("devDependencies", {}))
    modules = path / "node_modules"
    ready = all((modules / name / "package.json").is_file() for name in required)
    flags = ["--omit=dev", "--ignore-scripts"] if fork else ["--legacy-peer-deps", "--include=dev"]
    if ready and not stamp.exists():
        ready = subprocess.call(["npm.cmd", "ls", "--depth=0", *flags], cwd=path,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0
    if not ready or saved(stamp) not in ("", key):
        print(f"安装 {path.name} 依赖…", flush=True)
        run("npm.cmd", "ci", *flags, "--no-audit", "--no-fund", cwd=path)
    remember(stamp, key)

def engine_deps(path):
    artifacts = ("node_modules/next/package.json", "node_modules/tsx/package.json",
                 "public/vendor/standalone-player/player.min.js",
                 "packages/@openmaic/renderer/dist/index.js", "packages/@openmaic/exporter/dist/index.js")
    def ready():
        return all((path / file).is_file() for file in artifacts)

    if not ready():
        print("安装 OpenMAIC 依赖并构建播放器，首次准备需要几分钟…", flush=True)
        run("npm.cmd", "exec", "--yes", "--package=pnpm@10.28.0", "--", "pnpm",
            "install", "--frozen-lockfile", "--reporter=append-only", cwd=path)
        if not ready():
            raise RuntimeError("OpenMAIC 安装未完成，请检查 pnpm 安装日志。")


def build(node_version):
    # Include modified and untracked source files, but never hash a generated build.
    files = run("git", "ls-files", "--cached", "--others", "--exclude-standard", "-z",
                cwd=WEB, capture=True).split("\0")
    sources = [WEB / f for f in files if f and not f.startswith(("tests/", "public/pdfjs/"))
               and (WEB / f).is_file()]
    key = node_version + ":" + fingerprint(sources)
    target = WEB / DIST / "standalone"
    stamp = target / "classroom.build"
    if (saved(stamp) == key and (target / "server.js").is_file()
            and (target / DIST / "BUILD_ID").is_file() and (target / DIST / "static").is_dir()):
        print("复用上次的知翎网页构建。")
        return
    print("构建知翎课堂版网页…", flush=True)
    env = os.environ | dict(NEXT_PUBLIC_CN_HOME="1", NEXT_PUBLIC_CN_CHAT_HOME="1",
                            NEXT_PUBLIC_CN_COMMUNITY="0", NEXT_TELEMETRY_DISABLED="1",
                            DEEPTUTOR_NEXT_DIST_DIR=DIST)
    run("npm.cmd", "run", "build", cwd=WEB, env=env)
    if not (target / "server.js").is_file():
        raise RuntimeError("构建未生成知翎课堂版网页。")
    remember(stamp, key)


def preflight():
    if not (3, 11) <= sys.version_info[:2] < (3, 15) or sys.maxsize < 2**32:
        raise RuntimeError("需要 64 位 Python 3.11 至 3.14。")
    for tool in ("git", "node", "npm.cmd"):
        if not shutil.which(tool):
            raise RuntimeError(f"未找到 {tool}，请安装 Git 和 Node.js 24（含 npm）。")
    version = run("node", "-p", "process.versions.node", capture=True)
    if int(version.split(".")[0]) < 24 or run("node", "-p", "process.arch", capture=True) != "x64":
        raise RuntimeError("请安装 Windows x64 版 Node.js 24 或更高版本。")
    return version


def prepare():
    version = preflight()
    print("1/5  检查 Python 环境…", flush=True)
    python_deps()
    print("2/5  检查课件精讲与网页依赖…", flush=True)
    npm_deps(FORK, fork=True)
    npm_deps(WEB)
    print("3/5  检查 OpenMAIC 版本和依赖…", flush=True)
    engine = checkout()
    engine_deps(engine)
    print("4/5  检查知翎网页构建…", flush=True)
    build(version)
    return engine


def port_free(port):
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def ensure_ports_free():
    busy = [str(port) for port in PORTS if not port_free(port)]
    if busy:
        raise RuntimeError(f"端口 {'、'.join(busy)} 已被占用，可能已经有一份知翎在运行。请先关闭原窗口或占用端口的程序后重试。")


def model_ready():
    try:
        with build_opener(ProxyHandler({})).open("http://127.0.0.1:11434/api/tags", timeout=2) as response:
            return any(item.get("name") == MODEL for item in json.load(response).get("models", []))
    except (OSError, ValueError):
        return False


def engine_up():
    try:
        with build_opener(ProxyHandler({})).open(ORIGIN + "/api/health", timeout=2) as response:
            return json.load(response).get("status") == "ok"
    except (OSError, ValueError):
        return False


def wait_engine(process, seconds=420):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"OpenMAIC 引擎启动失败（退出码 {process.returncode}），请查看上方日志。")
        if engine_up():
            return
        time.sleep(1)
    raise RuntimeError("等待 OpenMAIC 引擎超时。请检查 19069 端口和上方日志后重试。")


def stop(process):
    if process is None or process.poll() is not None:
        return
    if os.name == "nt":
        subprocess.call(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        process.terminate()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()


def launch(engine, *, open_browser=True):
    ensure_ports_free()
    if not model_ready():
        print(f"提示：未检测到 Ollama 模型 {MODEL}，AI 生成课堂暂不可用；教材随堂练习仍可使用。", flush=True)
        print(f"      需要 AI 生成课堂时，请安装并启动 Ollama 后执行：ollama pull {MODEL}", flush=True)
    env = {k: v for k, v in os.environ.items()
           if k not in ("CAMPUS_MODEL_STOP", "DEEPTUTOR_MODEL_RUNTIME_MODE", "DEEPTUTOR_REGRESSION_MODE")}
    site = ROOT / ".venv" / "Lib" / "site-packages"
    env["PYTHONUTF8"] = "1"
    env["PYTHONPATH"] = str(site) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    print("启动 AI 互动课堂引擎（首次启动需要初始化本机数据库，请稍候）…", flush=True)
    process = subprocess.Popen([str(PYTHON), "-m", "scripts.openmaic_local", str(engine)],
                               cwd=ROOT, env=env)
    try:
        wait_engine(process)
        print(f"引擎已就绪：{ORIGIN}", flush=True)
        print(f"启动知翎前后端，完成后自动打开：{CLASSROOM}", flush=True)
        args = [str(PYTHON), "-m", "scripts.lecture_local", "--classroom"]
        if not open_browser:
            args.append("--quiet")
        code = subprocess.call(args, cwd=ROOT, env=env)
        if code != 0:
            raise RuntimeError(f"知翎前后端异常退出（退出码 {code}），请查看上方日志。")
        print("知翎已停止。", flush=True)
    except KeyboardInterrupt:
        print("\n知翎已停止。", flush=True)
    finally:
        stop(process)


def main(argv=None):
    parser = argparse.ArgumentParser(description="一键准备并启动知翎（含 AI 互动课堂）")
    parser.add_argument("--prepare-only", action="store_true", help="只检查和安装依赖，不启动服务")
    parser.add_argument("--no-browser", action="store_true", help="启动后不自动打开浏览器")
    args = parser.parse_args(argv)
    try:
        ensure_ports_free()
        engine = prepare()
        if args.prepare_only:
            print(f"准备完成，OpenMAIC 位于 {engine}", flush=True)
            return 0
        print("5/5  启动服务…", flush=True)
        launch(engine, open_browser=not args.no_browser)
    except subprocess.CalledProcessError as exc:
        print(f"\n启动失败：命令执行失败 {exc.cmd}（退出码 {exc.returncode}），请查看上方日志。", file=sys.stderr, flush=True)
        return 1
    except (RuntimeError, OSError) as exc:
        print(f"\n启动失败：{exc}", file=sys.stderr, flush=True)
        return 1
    except KeyboardInterrupt:
        print("\n已取消。", file=sys.stderr, flush=True)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
