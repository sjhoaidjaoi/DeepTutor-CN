#!/usr/bin/env bash
set -euo pipefail
umask 077
if [ "$#" -lt 2 ]; then
    echo "Usage: $0 <archive.tar.gz> <external-anchor-ledger.json>" >&2
    exit 2
fi
cd "$(dirname "$0")/../.."
ARCHIVE="$1"
ANCHOR_LEDGER="$2"
test ! -e "$ARCHIVE"
case "$(realpath -m "$ANCHOR_LEDGER")" in
    "$(realpath -m "$PWD/data")"*) echo "External anchor ledger must be outside data/" >&2; exit 2 ;;
esac
python3 scripts/docker_compose.py --campus stop
tar -czf "$ARCHIVE" --exclude=data/system/auth/auth_secret data
sha256sum "$ARCHIVE" > "$ARCHIVE.sha256"
python3 - "$ARCHIVE" "$ANCHOR_LEDGER" "$PWD/data" <<'PY'
import hashlib, json, pathlib, sys
from datetime import datetime, timezone

archive = pathlib.Path(sys.argv[1])
ledger_path = pathlib.Path(sys.argv[2])
data_dir = pathlib.Path(sys.argv[3])
archive_sha = hashlib.sha256(archive.read_bytes()).hexdigest()
auth_h = hashlib.sha256()
for rel in ("system/auth/revoked.json", "system/auth/revoked_sessions.json", "system/auth/users.json", "system/auth/revoked.initialized"):
    p = data_dir / rel
    if p.is_file():
        auth_h.update(rel.encode() + b"\0" + p.read_bytes() + b"\0")
ledger_path.parent.mkdir(parents=True, exist_ok=True)
ledger = {"latest_seq": 0, "entries": []}
if ledger_path.exists():
    ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
seq = int(ledger.get("latest_seq") or 0) + 1
ledger.setdefault("entries", []).append({
    "seq": seq,
    "created_at": datetime.now(timezone.utc).isoformat(),
    "archive_name": archive.name,
    "archive_sha256": archive_sha,
    "authority_digest": auth_h.hexdigest(),
    "backup_type": "full_volume",
})
ledger["latest_seq"] = seq
tmp = ledger_path.with_name(f".{ledger_path.name}.tmp")
tmp.write_text(json.dumps(ledger, indent=2), encoding="utf-8")
tmp.replace(ledger_path)
print(f"anchor seq={seq} recorded at {ledger_path}")
PY
# Intentionally leave services stopped until the operator verifies the archive.
