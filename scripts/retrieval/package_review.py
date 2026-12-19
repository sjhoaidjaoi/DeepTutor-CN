"""Seal the Phase 02.9 review package from committed files and verify extraction."""

import argparse
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[2]
BASELINE = "baseline/phase-02-8-accepted"
REPORT = "docs-cn/phase-02-9/"
MANIFEST = REPORT + "review-package-manifest.txt"
VERIFICATION = REPORT + "logs/archive-verification.log"
SOURCE_MANIFEST = REPORT + "source-manifest.sha256"


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def sha_manifest(entries):
    return "".join(f"{sha256(data).hexdigest()}  {name}\n" for name, data in sorted(entries.items()))


def write_archive(path, entries):
    with ZipFile(path, "w", compresslevel=6) as archive:
        for name, data in sorted(entries.items()):
            archive.writestr(name, data, compress_type=ZIP_DEFLATED)


def verify_archive(path, entries, manifest, directory):
    with ZipFile(path) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)) or set(names) != set(entries):
            raise RuntimeError("Archive paths are duplicated, missing or unexpected.")
        for name in names:
            pure = PurePosixPath(name)
            if pure.is_absolute() or ".." in pure.parts or "\\" in name or ":" in name:
                raise RuntimeError(f"Unsafe archive path: {name}")
        if archive.testzip() is not None:
            raise RuntimeError("Archive CRC check failed.")
        archive.extractall(directory)
    for line in manifest.splitlines():
        expected, name = line.split("  ", 1)
        if sha256((directory / name).read_bytes()).hexdigest() != expected:
            raise RuntimeError(f"Checksum mismatch: {name}")
    for name in (MANIFEST, VERIFICATION):
        if name in entries and (directory / name).read_bytes() != entries[name]:
            raise RuntimeError(f"Archive metadata mismatch: {name}")
    return len(names)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output_directory", type=Path)
    args = parser.parse_args()
    output = args.output_directory.resolve()
    output.mkdir(parents=True, exist_ok=True)
    status = git("status", "--porcelain=v1")
    if status.strip():
        raise RuntimeError("Create the local review commit before sealing the archive.")
    commit = git("rev-parse", "HEAD").decode().strip()
    changes = git("diff", "--name-only", "--diff-filter=ACMR", "-z", BASELINE, commit)
    names = changes.decode().rstrip("\0").split("\0")
    names.extend(["LICENSE"])
    with ZipFile(BytesIO(git("archive", "--format=zip", commit, "--", *names))) as archive:
        entries = {name: archive.read(name) for name in archive.namelist() if not name.endswith("/")}
    if set(entries) != set(names):
        raise RuntimeError(f"Committed files missing from archive: {sorted(set(names) - set(entries))}")
    entries[REPORT + "logs/git-diff.patch"] = git("diff", "--binary", BASELINE, commit)
    entries[REPORT + "logs/git-status-final.txt"] = (
        b"HEAD " + commit.encode() + b"\n" + git("status", "--short", "--branch")
    )
    entries[SOURCE_MANIFEST] = sha_manifest({
        name: data for name, data in entries.items()
        if name.startswith(("deeptutor/", "web/", "tests/", "scripts/", "datasets/"))
    }).encode()
    manifest = sha_manifest(entries)
    excluded = (
        "# Excluded metadata entries (the manifest cannot hash itself and the archive "
        "validation receipt is written after the first verification):\n"
        f"# {MANIFEST}\n# {VERIFICATION}\n"
    )
    entries[MANIFEST] = (excluded + manifest).encode()
    destination = output / "phase-02-9-review.zip"
    with TemporaryDirectory(dir=output, prefix="phase029-verify-") as tmp:
        audit = Path(tmp)
        initial = audit / "candidate.zip"
        write_archive(initial, entries)
        count = verify_archive(initial, entries, manifest, audit / "first-extraction")
        receipt = (
            f"Verified candidate from commit {commit}.\n"
            f"Extracted {count} unique entries into a temporary directory.\n"
            f"Matched {len(manifest.splitlines())} SHA-256 digests to extracted files.\n"
            "Verified CRCs and checked the manifest bytes.\n"
            "The final ZIP adds this verification receipt. The final seal log is provided beside it.\n"
        )
        entries[VERIFICATION] = receipt.encode()
        sealed = audit / "sealed.zip"
        write_archive(sealed, entries)
        final_count = verify_archive(sealed, entries, manifest, audit / "final-extraction")
        sealed.replace(destination)
    digest = sha256(destination.read_bytes()).hexdigest()
    (output / "phase-02-9-review.zip.sha256").write_text(
        f"{digest}  {destination.name}\n", encoding="utf-8"
    )
    (output / "phase-02-9-archive-verification.log").write_text(
        receipt + f"Final verification: {final_count} unique entries, "
        f"{len(manifest.splitlines())} matching digests and matching metadata.\n"
        f"SEALED SHA256 {digest}\n",
        encoding="utf-8",
    )
    print(f"{destination}\nSHA256 {digest}\nEntries: {final_count}")


if __name__ == "__main__":
    main()
