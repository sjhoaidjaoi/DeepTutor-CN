"""06-T and 06-U local learning acceptance. Always offline, fresh isolated data."""
import argparse
import json
import os
from pathlib import Path


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--check",action="store_true",help="run the simulated collaboration journey")
    mode.add_argument("--check-local",action="store_true",help="exercise the actual offline student path")
    mode.add_argument("--chat", action="store_true", help="open the 06-U practice chat")
    mode.add_argument("--check-chat", action="store_true", help="verify the offline practice chat")
    args=parser.parse_args()
    chat = args.chat or args.check_chat
    batch = "06-U" if chat else "06-T"
    build = ".next-cn06u-build" if chat else ".next-cn06t-build"
    os.environ.update(DEEPTUTOR_MODEL_RUNTIME_MODE="offline_test",CAMPUS_MODEL_STOP="1",
                      DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED="0",LIVE_MODEL_AUTHORIZATION="PENDING",
                      NEXT_TELEMETRY_DISABLED="1",LITELLM_LOCAL_MODEL_COST_MAP="True",
                      DEEPTUTOR_NEXT_DIST_DIR=build)
    from scripts import cn_study_precision as s
    project=Path(__file__).resolve().parents[1]
    if not (project/"web"/build/"standalone/server.js").is_file():
        raise SystemExit(f"请先构建 {batch} 网页端，或使用项目目录中的启动脚本。")
    root=s.tutor.prepare("check",tag=batch)
    from deeptutor.services.cn_study import team_ai
    s.tutor.web.seed(root,term=batch)
    s.previous.seed(with_history=not chat)
    s.extras()
    s.transfer_course()
    print(batch,root,flush=True)
    print("仅用于本机离线验收。每次启动会生成独立示例库。请勿输入隐私资料。",flush=True)
    if args.check:
        client=s.Simulation()
        team_ai.provider=client
        (root/"cases.json").write_text(json.dumps([s.FIRST,s.SECOND,s.CODE,*s.EXTRA]),encoding="utf8")
    try:
        script="student.cjs" if args.check_local else "browser.cjs"
        browser = project/"docs/agent/evidence/web-06t-1219"/script
        if chat:
            browser = project/"web/tests/e2e/study-chat.cjs"
        s.tutor.web.serve(root, args.check or args.check_local or args.check_chat, False,
                          batch=batch, ports=(19033,19034) if chat else (19031,19032),
                          browser_script=browser)
        if args.check:
            assert client.peak>=2
            print("模拟并发峰值", client.peak)
    finally:
        team_ai.provider=None


if __name__=="__main__":
    main()
