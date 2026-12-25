"""Use the existing isolated course model and ledger without enabling cloud text lessons."""
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from threading import Timer
from pathlib import Path


class PhotoModel:
    def __init__(self, env, origin):
        self.env = dict(env)
        self.origin = origin

    @contextmanager
    def team(self, progress):
        # Keep recognition and review in one isolated process for this turn only.
        with subprocess.Popen(
            [sys.executable, "-S", "-u", "-m", "scripts.joint_model"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env=self.env, cwd=Path(__file__).resolve().parents[1],
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as process:
            timer = Timer(145, process.kill)
            timer.start()

            def exchange(**packet):
                if (packet["kind"] == "solve" and not packet["image"]
                        and not packet["topic"] and not packet["quotes"]):
                    from scripts.dialog_plan import arithmetic
                    local = arithmetic(packet["question"])
                    if local:
                        return local
                process.stdin.write(json.dumps(packet).encode() + b"\n")
                process.stdin.flush()
                while line := process.stdout.readline():
                    frame = json.loads(line)
                    if frame.get("error") == 429:
                        raise PermissionError
                    if "delta" in frame or "reset" in frame:
                        progress(frame)
                    elif "stage" in frame:
                        progress(frame["stage"])
                    elif "result" in frame:
                        return frame["result"]
                    else:
                        break
                raise RuntimeError("JOINT_UNAVAILABLE")

            try:
                yield exchange
            finally:
                timer.cancel()
                if process.poll() is None:
                    process.kill()

    def __call__(self, prompt, image):
        try:
            result = subprocess.run(
                [sys.executable, "-S", "-m", "scripts.photo_model"],
                input=json.dumps({"prompt": prompt, "images": [image]}).encode(),
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=110, check=True,
                env=self.env, cwd=Path(__file__).resolve().parents[1],
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.SubprocessError as exc:
            print("图片答题进程未完成", type(exc).__name__, flush=True)
            raise
        data = json.loads(result.stdout)
        if data.get("paused"):
            raise PermissionError
        if "error" in data:
            print("图片答题未完成", data["error"], flush=True)
            raise RuntimeError("PHOTO_UNAVAILABLE")
        return data["answer"]


if __name__ == "__main__":
    import asyncio
    import contextlib

    with contextlib.redirect_stdout(sys.stderr):
        from scripts import lecture_model as managed

        home = Path(os.environ["DEEPTUTOR_HOME"])
        try:
            if (home / "STOP").exists() or (home.parent / "STOP").exists():
                raise managed.pilot.Stop("已停止")
            client = managed.connect(home)
            reply = asyncio.run(managed.reply(client, json.load(sys.stdin.buffer), lambda _: None))
        except managed.pilot.Stop as exc:
            paused = "额度" in str(exc) or "急停" in str(exc) or "已停用" in str(exc) or "已停止" == str(exc)
            reply = {"paused": True} if paused else {"error":"ProviderStop"}
        except Exception as exc:
            # Never print exception details, credentials, images, or student questions.
            reply = {"error": type(exc).__name__}
    print(json.dumps(reply))
