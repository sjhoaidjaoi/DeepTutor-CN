from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from scripts import classroom_setup as setup


class FakeProcess:
    def __init__(self, code=None):
        self.pid = 12345
        self.returncode = code

    def poll(self):
        return self.returncode


def test_fingerprint_tracks_content_and_ignores_order(tmp_path: Path):
    first = tmp_path / "a.txt"
    second = tmp_path / "b.txt"
    first.write_text("one", encoding="utf8")
    second.write_text("two", encoding="utf8")

    baseline = setup.fingerprint([second, first])
    assert baseline == setup.fingerprint([first, second])

    first.write_text("changed", encoding="utf8")
    assert setup.fingerprint([first, second]) != baseline


def test_download_reuses_checkout_at_pinned_revision(tmp_path: Path, monkeypatch):
    dest = tmp_path / "maic"
    dest.mkdir()
    monkeypatch.setattr(setup, "revision", lambda path: setup.REV)
    calls = []
    monkeypatch.setattr(setup, "run", lambda *args, **kwargs: calls.append(args))

    setup.download(dest)

    assert dest.is_dir() and calls == []


def test_download_rejects_checkout_at_other_revision(tmp_path: Path, monkeypatch):
    dest = tmp_path / "maic"
    dest.mkdir()
    monkeypatch.setattr(setup, "revision", lambda path: "0" * 40)

    with pytest.raises(RuntimeError, match="版本不符"):
        setup.download(dest)

    assert dest.is_dir()


def test_download_fetches_pinned_revision_into_place(tmp_path: Path, monkeypatch):
    dest = tmp_path / "Zhiling" / ("maic-" + setup.REV[:7])
    calls = []

    def fake_run(*args, **kwargs):
        calls.append(args)
        if args[:2] == ("git", "rev-parse"):
            return setup.REV
        return ""

    monkeypatch.setattr(setup, "run", fake_run)

    setup.download(dest)

    assert [args[1] for args in calls[:2]] == ["init", "fetch"]
    assert "checkout" in calls[2] and setup.REV in calls[2]
    assert calls[3][:2] == ("git", "rev-parse")
    assert setup.UPSTREAM in calls[1] and setup.REV in calls[1]
    assert dest.is_dir()
    assert not list(dest.parent.glob("fetch-*"))


def test_download_failure_explains_how_to_recover(tmp_path: Path, monkeypatch):
    dest = tmp_path / "maic"

    def fake_run(*args, **kwargs):
        if args[1] == "fetch":
            raise subprocess.CalledProcessError(128, args)
        return ""

    monkeypatch.setattr(setup, "run", fake_run)

    with pytest.raises(RuntimeError, match="下载 OpenMAIC 失败"):
        setup.download(dest)

    assert not dest.exists()


def test_checkout_uses_override_and_rejects_deploy_config(tmp_path: Path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    repo = tmp_path / "OpenMAIC"
    repo.mkdir()
    (state / "engine-path.txt").write_text(str(repo), encoding="utf8")
    monkeypatch.setattr(setup, "STATE", state)
    monkeypatch.setattr(setup, "revision", lambda path: setup.REV)

    assert setup.checkout() == repo.resolve()

    (repo / ".env.local").write_text("SECRET=1", encoding="utf8")
    with pytest.raises(RuntimeError, match="部署配置"):
        setup.checkout()


def test_checkout_rejects_override_at_other_revision(tmp_path: Path, monkeypatch):
    state = tmp_path / "state"
    state.mkdir()
    repo = tmp_path / "OpenMAIC"
    repo.mkdir()
    (state / "engine-path.txt").write_text(str(repo), encoding="utf8")
    monkeypatch.setattr(setup, "STATE", state)
    monkeypatch.setattr(setup, "revision", lambda path: "0" * 40)

    with pytest.raises(RuntimeError, match="需要 OpenMAIC"):
        setup.checkout()


def test_checkout_downloads_to_local_app_data_by_default(tmp_path: Path, monkeypatch):
    state = tmp_path / "state"
    local = tmp_path / "local"
    monkeypatch.setattr(setup, "STATE", state)
    monkeypatch.setenv("LOCALAPPDATA", str(local))
    downloaded = []

    def fake_download(dest):
        downloaded.append(dest)
        dest.mkdir(parents=True)

    monkeypatch.setattr(setup, "download", fake_download)

    assert setup.checkout() == local / "Zhiling" / ("maic-" + setup.REV[:7])
    assert downloaded == [local / "Zhiling" / ("maic-" + setup.REV[:7])]


def test_preflight_requires_node_24_x64(monkeypatch):
    monkeypatch.setattr(setup.sys, "version_info", (3, 13, 0))
    monkeypatch.setattr(setup.sys, "maxsize", 2**63)
    monkeypatch.setattr(setup.shutil, "which", lambda tool: "C:/bin/" + tool)

    outputs = iter(["22.23.4"])
    monkeypatch.setattr(setup, "run", lambda *args, **kwargs: next(outputs))
    with pytest.raises(RuntimeError, match="Node.js 24"):
        setup.preflight()

    outputs = iter(["24.21.0", "arm64"])
    monkeypatch.setattr(setup, "run", lambda *args, **kwargs: next(outputs))
    with pytest.raises(RuntimeError, match="Node.js 24"):
        setup.preflight()

    outputs = iter(["24.21.0", "x64"])
    monkeypatch.setattr(setup, "run", lambda *args, **kwargs: next(outputs))
    assert setup.preflight() == "24.21.0"


def test_ensure_ports_free_names_busy_port(monkeypatch):
    monkeypatch.setattr(setup, "port_free", lambda port: port != 19066)
    with pytest.raises(RuntimeError, match="19066"):
        setup.ensure_ports_free()


def test_python_deps_repairs_missing_calendar_even_with_cached_stamp(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(setup, "STATE", tmp_path)
    monkeypatch.setattr(setup, "PYTHON", Path(setup.sys.executable))
    calls = []
    monkeypatch.setattr(setup, "run", lambda *args, **kwargs: calls.append(args))
    monkeypatch.setattr(setup.subprocess, "call", lambda *args, **kwargs: 0)
    setup.python_deps()
    assert not calls

    def missing_calendar(args, **kwargs):
        return int("dateutil.rrule" in args[-1])

    monkeypatch.setattr(setup.subprocess, "call", missing_calendar)
    setup.python_deps()
    assert "requirements/modules/calendar.txt" in calls[0]
    assert calls[-1][1] == "-c" and "dateutil.rrule" in calls[-1][2]


def test_engine_deps_installs_once_and_rechecks_artifacts(tmp_path: Path, monkeypatch):
    runs = []

    def fake_run(*args, **kwargs):
        runs.append(args)
        for name in ("node_modules/next/package.json", "node_modules/tsx/package.json",
                     "public/vendor/standalone-player/player.min.js",
                     "packages/@openmaic/renderer/dist/index.js",
                     "packages/@openmaic/exporter/dist/index.js"):
            target = tmp_path / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("{}", encoding="utf8")
        return ""

    monkeypatch.setattr(setup, "run", fake_run)

    setup.engine_deps(tmp_path)

    assert len(runs) == 1
    assert runs[0][:7] == ("npm.cmd", "exec", "--yes", "--package=pnpm@10.28.0", "--", "pnpm", "install")
    assert "--frozen-lockfile" in runs[0]

    setup.engine_deps(tmp_path)
    assert len(runs) == 1


def test_wait_engine_returns_when_health_is_ok(monkeypatch):
    monkeypatch.setattr(setup, "engine_up", lambda: True)
    setup.wait_engine(FakeProcess())


def test_wait_engine_reports_engine_exit():
    with pytest.raises(RuntimeError, match="退出码 9"):
        setup.wait_engine(FakeProcess(9))


def test_wait_engine_times_out(monkeypatch):
    monkeypatch.setattr(setup, "engine_up", lambda: False)
    monkeypatch.setattr(setup.time, "sleep", lambda seconds: None)
    moments = iter([0.0, 10000.0])
    monkeypatch.setattr(setup.time, "monotonic", lambda: next(moments))

    with pytest.raises(RuntimeError, match="超时"):
        setup.wait_engine(FakeProcess(), seconds=1)


def test_launch_starts_engine_then_web_and_stops_engine(monkeypatch):
    monkeypatch.setattr(setup, "ensure_ports_free", lambda: None)
    monkeypatch.setattr(setup, "model_ready", lambda: True)
    monkeypatch.setenv("CAMPUS_MODEL_STOP", "1")
    events = []
    engine = Path("D:/OpenMAIC")

    def fake_popen(args, **kwargs):
        events.append(("popen", args, kwargs))
        return FakeProcess()

    def fake_call(args, **kwargs):
        events.append(("call", args, kwargs))
        return 0

    monkeypatch.setattr(setup.subprocess, "Popen", fake_popen)
    monkeypatch.setattr(setup.subprocess, "call", fake_call)
    monkeypatch.setattr(setup, "wait_engine", lambda process: events.append(("wait",)))
    monkeypatch.setattr(setup, "stop", lambda process: events.append(("stop", process)))

    setup.launch(engine, open_browser=False)

    assert [event[0] for event in events] == ["popen", "wait", "call", "stop"]
    assert events[0][1] == [str(setup.PYTHON), "-m", "scripts.openmaic_local", str(engine)]
    assert events[2][1] == [str(setup.PYTHON), "-m", "scripts.lecture_local", "--classroom", "--quiet"]
    env = events[0][2]["env"]
    assert "CAMPUS_MODEL_STOP" not in env and env["PYTHONUTF8"] == "1"
    assert env["PYTHONPATH"].split(setup.os.pathsep)[0] == str(setup.ROOT / ".venv" / "Lib" / "site-packages")


def test_launch_opens_browser_by_default_and_reports_web_failure(monkeypatch):
    monkeypatch.setattr(setup, "ensure_ports_free", lambda: None)
    monkeypatch.setattr(setup, "model_ready", lambda: True)
    monkeypatch.setattr(setup.subprocess, "Popen", lambda args, **kwargs: FakeProcess())
    monkeypatch.setattr(setup, "wait_engine", lambda process: None)
    calls = []

    def failing_call(args, **kwargs):
        calls.append(args)
        return 7

    monkeypatch.setattr(setup.subprocess, "call", failing_call)
    stopped = []
    monkeypatch.setattr(setup, "stop", lambda process: stopped.append(process))

    with pytest.raises(RuntimeError, match="退出码 7"):
        setup.launch(Path("D:/OpenMAIC"))

    assert "--quiet" not in calls[0]
    assert len(stopped) == 1


def test_launch_hints_when_model_is_missing(monkeypatch, capsys):
    monkeypatch.setattr(setup, "ensure_ports_free", lambda: None)
    monkeypatch.setattr(setup, "model_ready", lambda: False)
    monkeypatch.setattr(setup.subprocess, "Popen", lambda args, **kwargs: FakeProcess())
    monkeypatch.setattr(setup, "wait_engine", lambda process: None)
    monkeypatch.setattr(setup.subprocess, "call", lambda args, **kwargs: 0)
    monkeypatch.setattr(setup, "stop", lambda process: None)

    setup.launch(Path("D:/OpenMAIC"), open_browser=False)

    output = capsys.readouterr().out
    assert "qwen2.5:1.5b" in output
    assert "教材随堂练习仍可使用" in output


def test_main_prepare_only_skips_launch(monkeypatch, capsys, tmp_path: Path):
    monkeypatch.setattr(setup, "ensure_ports_free", lambda: None)
    engine = tmp_path / "maic"
    monkeypatch.setattr(setup, "prepare", lambda: engine)
    monkeypatch.setattr(setup, "launch", lambda *args, **kwargs: pytest.fail("should not launch"))

    assert setup.main(["--prepare-only"]) == 0

    output = capsys.readouterr().out
    assert "准备完成" in output and str(engine) in output


def test_main_reports_failure_and_returns_nonzero(monkeypatch, capsys):
    monkeypatch.setattr(setup, "ensure_ports_free", lambda: None)

    def fail():
        raise RuntimeError("下载 OpenMAIC 失败。请检查 GitHub 连接和磁盘空间后重试。")

    monkeypatch.setattr(setup, "prepare", fail)

    assert setup.main([]) == 1

    captured = capsys.readouterr()
    assert "启动失败：下载 OpenMAIC 失败" in captured.err
