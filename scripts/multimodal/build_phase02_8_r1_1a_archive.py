"""Build and verify the Phase 02.8-R1.1a review package.

The builder deliberately excludes its own package manifest, the post-packaging
verification log and the ZIP itself. Every other ZIP entry appears exactly once
in ``review-package-manifest.txt``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[2]
ARTIFACT_DIR = REPO_ROOT / "docs-cn" / "phase-02-8-r1-1a"
PACKAGE_NAME = "phase-02-8-r1-1a-review.zip"
PACKAGE_PATH = REPO_ROOT / PACKAGE_NAME
REVIEW_MANIFEST = ARTIFACT_DIR / "review-package-manifest.txt"
SOURCE_MANIFEST = ARTIFACT_DIR / "source-manifest.sha256"
VERIFICATION_LOG = ARTIFACT_DIR / "archive-verification.log"

SOURCE_FILES = (
    "deeptutor/services/llm/multimodal.py",
    "deeptutor/services/multimodal/__init__.py",
    "deeptutor/services/multimodal/image_security.py",
    "deeptutor/services/session/turns/executor.py",
    "docs/agent/CURRENT_STATE.md",
    "docs/agent/HANDOFF.md",
    "docs/agent/KNOWN_ISSUES.md",
    "docs/agent/ROADMAP.md",
    "docs/agent/TASKS.md",
    "docs/agent/TEST_ACCEPTANCE.md",
    "web/components/chat/home/StandaloneComposer.tsx",
    "web/features/chat/components/ChatWorkspace.tsx",
    "web/features/chat/controllers/pending-attachments.ts",
    "web/locales/en/app.json",
    "web/locales/zh/app.json",
)

TEST_FILES = (
    "scripts/multimodal/build_phase02_8_r1_1a_archive.py",
    "scripts/multimodal/run_phase02_8_r1_1_browser_acceptance.py",
    "tests/services/multimodal/test_phase02_8_r1_1_base64_and_url_batch.py",
    "web/playwright.phase02-8-r1-1.config.ts",
    "web/tests/pending-attachments.test.ts",
    "web/tests/phase02-8-r1-1a-security.browser.spec.ts",
)

POST_PACKAGE_EXCLUSIONS = {
    f"docs-cn/phase-02-8-r1-1a/{REVIEW_MANIFEST.name}",
    f"docs-cn/phase-02-8-r1-1a/{VERIFICATION_LOG.name}",
    PACKAGE_NAME,
}

SECRET_PATTERNS = (
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"DASHSCOPE_API_KEY\s*=\s*[^\s'\"]+"),
    re.compile(r"Bearer\s+[A-Za-z0-9._\-]{24,}"),
    re.compile(r"AKIA[0-9A-Z]{16}"),
    re.compile(r"ghp_[A-Za-z0-9]{30,}"),
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git(*args: str, text: bool = False) -> str | bytes:
    completed = subprocess.run(
        ["git", *args],
        cwd=REPO_ROOT,
        check=True,
        capture_output=True,
        text=text,
        encoding="utf-8" if text else None,
    )
    return completed.stdout


def _require_clean_tree() -> None:
    status = str(_git("status", "--porcelain", text=True)).strip()
    if status:
        raise RuntimeError(
            "Archive snapshots must be built from a clean worktree. "
            f"Current entries:\n{status}"
        )


def _copy_snapshot(relative: str, destination_root: str) -> None:
    source = REPO_ROOT / relative
    if not source.is_file():
        raise FileNotFoundError(source)
    destination = ARTIFACT_DIR / destination_root / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def _write_git_diff(base_commit: str, code_commit: str) -> None:
    diff = _git("diff", "--binary", f"{base_commit}..{code_commit}")
    (ARTIFACT_DIR / "git-diff.patch").write_bytes(diff)


def _all_package_files() -> list[str]:
    files: list[str] = []
    for path in ARTIFACT_DIR.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(REPO_ROOT).as_posix()
        if relative in POST_PACKAGE_EXCLUSIONS:
            continue
        files.append(relative)
    return sorted(files)


def _write_source_manifest() -> None:
    # The source manifest cannot contain its own recursive hash. The package
    # manifest and verification log are produced after this snapshot.
    excluded = {
        SOURCE_MANIFEST.relative_to(REPO_ROOT).as_posix(),
        f"docs-cn/phase-02-8-r1-1a/{REVIEW_MANIFEST.name}",
        f"docs-cn/phase-02-8-r1-1a/{VERIFICATION_LOG.name}",
        PACKAGE_NAME,
    }
    entries: list[tuple[str, str]] = []
    for path in ARTIFACT_DIR.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(REPO_ROOT).as_posix()
        if relative in excluded:
            continue
        entries.append((_sha256(path), relative))
    entries.sort(key=lambda item: item[1])
    paths = [relative for _, relative in entries]
    if len(paths) != len(set(paths)):
        raise RuntimeError("duplicate source-manifest path")
    SOURCE_MANIFEST.write_text(
        "\n".join(f"{digest}  {relative}" for digest, relative in entries) + "\n",
        encoding="utf-8",
    )


def _write_review_manifest(code_commit: str) -> list[str]:
    package_files = _all_package_files()
    if len(package_files) != len(set(package_files)):
        raise RuntimeError("duplicate package-manifest path")
    lines = [
        "# Phase 02.8-R1.1a review package manifest",
        f"# package: {PACKAGE_NAME}",
        f"# source_commit: {code_commit}",
        f"# entries: {len(package_files)}",
        "# exclusions (cannot be self-referenced or produced after packaging):",
        f"#   {PACKAGE_NAME}",
        "#   docs-cn/phase-02-8-r1-1a/review-package-manifest.txt",
        "#   docs-cn/phase-02-8-r1-1a/archive-verification.log",
        f"# source_manifest_self_reference: excluded",
        *(
            f"{_sha256(REPO_ROOT / relative)}  {relative}"
            for relative in package_files
        ),
    ]
    REVIEW_MANIFEST.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return package_files


def _write_zip(package_files: list[str]) -> None:
    if PACKAGE_PATH.exists():
        PACKAGE_PATH.unlink()
    with zipfile.ZipFile(
        PACKAGE_PATH, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
    ) as archive:
        for relative in package_files:
            archive.write(REPO_ROOT / relative, arcname=relative)


def _parse_manifest(path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        digest, relative = line.split("  ", 1)
        if relative in entries:
            raise RuntimeError(f"duplicate manifest path: {relative}")
        entries[relative] = digest
    return entries


def _unsafe_path(name: str) -> bool:
    path = PurePosixPath(name)
    return path.is_absolute() or ".." in path.parts or "\\" in name


def _verify_package(package_files: list[str]) -> str:
    with zipfile.ZipFile(PACKAGE_PATH) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise RuntimeError("ZIP contains duplicate entry paths")
        if any(_unsafe_path(name) for name in names):
            raise RuntimeError("ZIP contains an unsafe entry path")
        if sorted(names) != sorted(package_files):
            missing = sorted(set(package_files) - set(names))
            extra = sorted(set(names) - set(package_files))
            raise RuntimeError(f"ZIP entries differ; missing={missing}, extra={extra}")

        with tempfile.TemporaryDirectory(prefix="p028r11a_archive_") as tmp:
            root = Path(tmp)
            archive.extractall(root)
            review_entries = _parse_manifest(REVIEW_MANIFEST)
            source_entries = _parse_manifest(SOURCE_MANIFEST)
            review_paths = set(review_entries)
            if review_paths != set(names):
                raise RuntimeError("review manifest does not cover every ZIP entry")
            for relative in names:
                extracted = root / relative
                if not extracted.is_file():
                    raise RuntimeError(f"missing extracted file: {relative}")
                actual = _sha256(extracted)
                if actual != review_entries[relative]:
                    raise RuntimeError(f"review manifest hash mismatch: {relative}")
            for relative, expected in source_entries.items():
                extracted = root / relative
                if not extracted.is_file():
                    raise RuntimeError(f"source manifest path missing: {relative}")
                if _sha256(extracted) != expected:
                    raise RuntimeError(f"source manifest hash mismatch: {relative}")

            forbidden = {
                ".sqlite",
                ".sqlite3",
                ".db",
                ".pem",
                ".key",
            }
            if any(Path(name).suffix.lower() in forbidden for name in names):
                raise RuntimeError("database or private-key artifact found in ZIP")

            secret_hits: list[str] = []
            for relative in names:
                extracted = root / relative
                try:
                    text = extracted.read_text(encoding="utf-8")
                except (UnicodeDecodeError, OSError):
                    continue
                for pattern in SECRET_PATTERNS:
                    if pattern.search(text):
                        secret_hits.append(relative)
                        break
            if secret_hits:
                raise RuntimeError(f"secret-pattern hits: {secret_hits}")

    zip_size = PACKAGE_PATH.stat().st_size
    zip_sha = _sha256(PACKAGE_PATH)
    source_manifest_sha = _sha256(SOURCE_MANIFEST)
    review_manifest_sha = _sha256(REVIEW_MANIFEST)
    log = [
        "# Phase 02.8-R1.1a review package verification",
        f"zip_path: {PACKAGE_PATH}",
        f"zip_size_bytes: {zip_size}",
        f"zip_sha256: {zip_sha}",
        f"package_entries: {len(package_files)}",
        "duplicate_paths: 0",
        "missing_files: 0",
        "extra_entries: 0",
        "unsafe_entry_paths: 0",
        "review_manifest_mismatches: 0",
        "source_manifest_mismatches: 0",
        "secret_pattern_hits: 0",
        "database_artifacts: 0",
        f"source_manifest_sha256: {source_manifest_sha}",
        f"review_manifest_sha256: {review_manifest_sha}",
        (
            "excluded_from_zip: "
            "phase-02-8-r1-1a-review.zip, "
            "review-package-manifest.txt (self-reference), "
            "archive-verification.log (post-packaging evidence)"
        ),
        "verdict: PASS",
    ]
    VERIFICATION_LOG.write_text("\n".join(log) + "\n", encoding="utf-8")
    return zip_sha


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-commit", required=True)
    parser.add_argument("--code-commit", required=True)
    args = parser.parse_args()

    _require_clean_tree()
    if not ARTIFACT_DIR.is_dir():
        raise FileNotFoundError(ARTIFACT_DIR)

    for relative in SOURCE_FILES:
        _copy_snapshot(relative, "source")
    for relative in TEST_FILES:
        _copy_snapshot(relative, "tests")
    _write_git_diff(args.base_commit, args.code_commit)
    _write_source_manifest()
    package_files = _write_review_manifest(args.code_commit)
    _write_zip(package_files)
    zip_sha = _verify_package(package_files)
    print(
        json.dumps(
            {
                "package": str(PACKAGE_PATH),
                "sha256": zip_sha,
                "size_bytes": PACKAGE_PATH.stat().st_size,
                "entries": len(package_files),
                "verification": str(VERIFICATION_LOG),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
