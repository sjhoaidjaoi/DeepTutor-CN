#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${CAMPUS_ORIGIN:?export CAMPUS_ORIGIN}"
export CAMPUS_MODEL_STOP=1
compose() { python3 scripts/docker_compose.py --campus "$@"; }
docker compose version
compose config --format json | python3 -c '
import json,sys
cfg=json.load(sys.stdin)["services"]
assert set(cfg)=={"deeptutor"}
svc=cfg["deeptutor"]
assert str(svc.get("user","")).startswith("1000") or ":" in str(svc.get("user",""))
assert "ALL" in (svc.get("cap_drop") or [])
ports=svc["ports"]
assert len(ports)==2 and {(p["host_ip"],int(p["published"]),p["target"]) for p in ports}=={("127.0.0.1",n,n) for n in (8001,3782)}
print(ports)'
python3 scripts/campus_preflight.py --json
nginx -t
compose build --no-cache
compose up -d --wait
compose ps
ss -lnt
curl -fsS http://127.0.0.1:8001/health/ready
curl -fsS "$CAMPUS_ORIGIN/api/auth/status" | python3 -c 'import json,sys; assert json.load(sys.stdin)["enabled"] is True'
test "$(curl -s -o /dev/null -w '%{http_code}' "$CAMPUS_ORIGIN/api/notebooks")" = 401
compose restart
compose up -d --wait
curl -fsS "$CAMPUS_ORIGIN/login" >/dev/null
