"""06-T local learning acceptance. Always offline, fresh isolated data."""
import argparse
import json
import os
from pathlib import Path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--check",action="store_true",help="run the simulated collaboration journey")
    mode.add_argument("--check-local",action="store_true",help="exercise the actual offline student path")
    args=parser.parse_args()
    os.environ.update(DEEPTUTOR_MODEL_RUNTIME_MODE="offline_test",CAMPUS_MODEL_STOP="1",
                      DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED="0",LIVE_MODEL_AUTHORIZATION="PENDING",
                      NEXT_TELEMETRY_DISABLED="1",LITELLM_LOCAL_MODEL_COST_MAP="True",
                      DEEPTUTOR_NEXT_DIST_DIR=".next-cn06t-build")
    from scripts import cn_study_precision as s
    project=Path(__file__).resolve().parents[1]
    if not (project/"web/.next-cn06t-build/standalone/server.js").is_file():
        raise SystemExit("请先构建 06-T 网页端，或使用项目目录中的启动脚本。")
    root=s.tutor.prepare("check",tag="06-T")
    from deeptutor.services.cn_study import team_ai
    s.tutor.web.seed(root,term="06-T")
    s.previous.seed()
    s.extras()
    s.transfer_course()
    print("06-T",root,flush=True)
    print("仅用于本机离线验收。每次启动会生成独立示例库。请勿输入隐私资料。",flush=True)
    if args.check:
        client=s.Simulation()
        team_ai.provider=client
        (root/"cases.json").write_text(json.dumps([s.FIRST,s.SECOND,s.CODE,*s.EXTRA]),encoding="utf8")
    try:
        script="student.cjs" if args.check_local else "browser.cjs"
        s.tutor.web.serve(root,args.check or args.check_local,False,batch="06-T",ports=(19031,19032),
                          browser_script=project/"docs/agent/evidence/web-06t-1219"/script)
        if args.check:
            assert client.peak>=2
            print("模拟并发峰值", client.peak)
    finally:
        team_ai.provider=None


if __name__=="__main__":
    main()
