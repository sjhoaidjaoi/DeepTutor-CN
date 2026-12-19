"""Run the 90 archived node IDs against isolated Git exports."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

from offline_runtime import REPO, isolated_env, project_node, verify_boundary


COMMITS = {
    "baseline": "921d8be2f9984a933c9aeb67b20c0f9d2188c23d",
    "phase01": "48a8718517638170cfd54a5c685ad0c7c84786c6",
}


def unpack_source(root: Path, commit: str) -> Path:
    source = root / "src"
    source.mkdir()
    archive = root / "source.tar"
    with archive.open("wb") as fd:
        subprocess.run(["git", "archive", "--format=tar", commit], cwd=REPO, stdout=fd, check=True)
    with tarfile.open(archive) as tar:
        tar.extractall(source, filter="data")
    archive.unlink()
    return source


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", choices=(*COMMITS, "working"))
    parser.add_argument("--extended-temp", action="store_true")
    parser.add_argument("--match", default="", help="run archived IDs containing this substring")
    args = parser.parse_args()
    root = Path(tempfile.mkdtemp(prefix=f"r1-{args.revision}-", dir=REPO / ".pytest_tmp"))
    revision = COMMITS.get(args.revision)
    source = unpack_source(root, revision) if revision else REPO
    data = json.loads((REPO / "docs-cn/phase-01/full-python-failures.json").read_text(encoding="utf-8-sig"))
    node_ids = [f"{row['file']}::{row['test']}" for row in data["items"]]
    node_ids = [node_id for node_id in node_ids if args.match in node_id]
    node = project_node()
    env = isolated_env(root, source, node)
    evidence = verify_boundary(node, env)
    print(json.dumps({"revision": args.revision, "commit": revision, "run": str(root), "boundary": evidence}), flush=True)
    pytest = [sys.executable, "-m", "pytest", "-p", "pytest_phase01_r1", "-p", "no:cacheprovider"]
    env["DEEPTUTOR_R1_PYTEST_REPORT"] = str(root / "collection.json")
    files = sorted({node_id.split("::", 1)[0] for node_id in node_ids})
    files = [file for file in files if (source / file).is_file()]
    with (root / "collection.log").open("wb") as log:
        subprocess.run(pytest + ["--collect-only", "-q", *files], cwd=source, env=env,
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
    collected = set(json.loads((root / "collection.json").read_text(encoding="utf-8"))["collected"])
    selected = [node_id for node_id in node_ids if node_id in collected]
    missing = [node_id for node_id in node_ids if node_id not in collected]
    (root / "missing.json").write_text(json.dumps(missing, ensure_ascii=False), encoding="utf-8")
    env["DEEPTUTOR_R1_PYTEST_REPORT"] = str(root / "result.json")
    basetemp = str(root / "bt")
    if args.extended_temp:
        basetemp = "\\\\?\\" + basetemp
    with (root / "result.log").open("wb") as log:
        result = subprocess.run(pytest + ["-q", "--tb=short", "-o", "console_output_style=count",
                                         "--basetemp", basetemp, *selected],
                                cwd=source, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=540)
    print(json.dumps({"selected": len(selected), "missing": missing, "exit_code": result.returncode}), flush=True)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
