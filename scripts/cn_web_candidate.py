"""Copy selected current source files to an isolated local Web build, without Git history."""
from hashlib import sha256
from pathlib import Path
import argparse
import subprocess


ROOT = Path(__file__).resolve().parents[1]
INCLUDE = (
    "deeptutor", "deeptutor_cli", "deeptutor_web", "web", "requirements",
    "LICENSE", "NOTICE", "pyproject.toml", "build_metadata.py",
    "scripts/build_modules.py", "build_support.py", "setup.py", "MANIFEST.in", "README.md",
    "scripts/cn_study_recovery.py", "scripts/campus_backup.py",
)


def sources():
    raw = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *INCLUDE],
        cwd=ROOT,
    )
    for name in sorted(set(raw.decode("utf8").split("\0")) - {""}):
        rel = Path(name)
        if "tests" in rel.parts or name.startswith(("web/playwright.", "web/vitest.", "web/AGENTS.")):
            continue
        if (rel.is_absolute() or ".." in rel.parts or rel.name.startswith(".env") or
                set(rel.parts) & {".git", "node_modules", "data", "__pycache__"} or
                rel.suffix in {".sqlite", ".db", ".pyc", ".pem", ".key", ".log"}):
            raise ValueError(f"Unexpected source {name}")
        src = ROOT / rel
        if not src.exists():
            if src.is_symlink():
                raise ValueError(f"Broken link {name}")
            continue
        if not src.is_file() or src.resolve() != src:
            raise ValueError(f"Invalid source {name}")
        yield name, src


def stage(target: Path, *, check=False):
    if target.resolve() != target.absolute() or not target.resolve().is_relative_to(ROOT / ".pytest_tmp"):
        raise ValueError("Choose a new directory under .pytest_tmp")
    if not check:
        target.mkdir(parents=True, exist_ok=False)
    manifest = []
    for name, src in sources():
        dest = target / name
        if dest.resolve() != dest.absolute():
            raise ValueError(f"Linked destination {name}")
        data = src.read_bytes()
        if not check:
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open("xb") as handle:
                handle.write(data)
        if dest.read_bytes() != data:
            raise ValueError(f"Content mismatch {name}")
        manifest.append(f"{sha256(data).hexdigest()}  {name}\n")
    content = "".join(manifest).encode()
    for name in ("pyproject.toml", "scripts/build_modules.py", "build_support.py",
                 "web/package-lock.json", "deeptutor/modules/manifests/knowledge.json"):
        if not (target / name).is_file():
            raise ValueError(f"Missing candidate input {name}")
    listing = target / "SOURCE.sha256"
    if not check:
        listing.write_bytes(content)
    if listing.read_bytes() != content:
        raise ValueError("Candidate manifest changed")
    print("files", len(manifest), "sha256", sha256(content).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    stage(args.target, check=args.check)
