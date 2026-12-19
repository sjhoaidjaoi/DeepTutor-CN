#!/usr/bin/env bash
set -euo pipefail
umask 077
# Retain the legacy implementation below for future independent verification.
echo "Campus V0.1 full_volume restore disabled" >&2
exit 2
if [ "$#" -lt 3 ]; then
    echo "Usage: $0 <archive.tar.gz> <target-dir> <external-anchor-ledger.json>" >&2
    exit 2
fi
ARCHIVE="$1"
TARGET_DIR="$2"
ANCHOR_LEDGER="$3"
test -f "$ARCHIVE"
test -f "$ANCHOR_LEDGER"
case "$(realpath -m "$ANCHOR_LEDGER")" in
    "$(realpath -m "$TARGET_DIR")"*) echo "External anchor ledger must live outside target directory" >&2; exit 2 ;;
esac
sha256sum -c "$ARCHIVE.sha256"
python3 - "$ARCHIVE" "$ANCHOR_LEDGER" <<'PY'
import hashlib, json, pathlib, sys

archive = pathlib.Path(sys.argv[1])
ledger_path = pathlib.Path(sys.argv[2])
ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
entries = ledger.get("entries")
if not isinstance(entries, list) or not entries:
    raise SystemExit("External anchor ledger is empty; unverified whole-volume restore blocked")
latest = entries[-1]
if int(latest.get("seq") or 0) != int(ledger.get("latest_seq") or 0):
    raise SystemExit("External anchor sequence mismatch")
actual_sha = hashlib.sha256(archive.read_bytes()).hexdigest()
if latest.get("archive_sha256") != actual_sha:
    raise SystemExit("Refusing whole-volume rollback: archive does not match latest external monotonic anchor")
print(f"anchor verified seq={latest['seq']}")
PY
mkdir "$TARGET_DIR"
python3 - "$ARCHIVE" "$TARGET_DIR" "$ANCHOR_LEDGER" <<'PY'
import hashlib, json, pathlib, secrets, sys, tarfile

archive_path = pathlib.Path(sys.argv[1])
target_dir = pathlib.Path(sys.argv[2])
ledger = json.loads(pathlib.Path(sys.argv[3]).read_text(encoding="utf-8"))
latest = ledger["entries"][-1]
with tarfile.open(archive_path) as archive:
    for entry in archive:
        if entry.name.startswith("/") or ".." in entry.name.split("/"):
            raise ValueError("Unsafe archive member path")
        if not (entry.isfile() or entry.isdir()):
            raise ValueError("Only regular files and directories may be restored")
    archive.extractall(target_dir, filter="data")
data_root = target_dir / "data"
auth_h = hashlib.sha256()
for rel in ("system/auth/revoked.json", "system/auth/revoked_sessions.json", "system/auth/users.json", "system/auth/revoked.initialized"):
    p = data_root / rel
    if p.is_file():
        auth_h.update(rel.encode() + b"\0" + p.read_bytes() + b"\0")
if latest.get("authority_digest") != auth_h.hexdigest():
    raise SystemExit("Authority digest inside restored snapshot disagrees with external monotonic anchor")
auth = data_root / "system/auth"
with (auth / "auth_secret").open("x") as key:
    key.write(secrets.token_hex(32))
PY
echo "Offline full-volume restore verified against external anchor. Reconcile any post-snapshot revocations before startup."
