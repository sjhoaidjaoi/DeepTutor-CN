"""Isolated student profiles. Only --home or --chat outside --check fetches public metadata."""
import argparse
import os
from pathlib import Path
import socket
import sys


def main(*, defense=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--home", action="store_true", help="06-W single student home")
    parser.add_argument("--chat", action="store_true", help="06-X course chat and public study tools")
    parser.add_argument("--verify-public", action="store_true",
                        help="06-X isolated browser check against public sources, no model")
    args = parser.parse_args(["--chat"] if defense else None)
    if args.verify_public:
        args.chat = args.check = True
    if args.chat:
        args.home = True
    tag, ports = ("06-W", (19037, 19038)) if args.home else ("06-V", (19035, 19036))
    if args.chat:
        tag, ports = "06-X", (19039, 19040)
    os.environ.update(NEXT_PUBLIC_CN_CHAT_HOME="1" if args.chat else "0",
                      DEEPTUTOR_CN_LIVE_STUDY="1" if args.chat or args.check else "0",
                      DEEPTUTOR_CN_EXTRACT="1" if args.chat and (not args.check or args.verify_public) else "0")
    if defense:
        root, client, ports = defense
    code = tag.replace("-", "").lower()
    os.environ.update(DEEPTUTOR_CN_CET_INDEX="1" if args.home else "0",
                      NEXT_PUBLIC_CN_HOME="1" if args.home else "0")
    project = Path(__file__).resolve().parents[1]
    for port in ports:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    deps = project / ".pytest_tmp" / "06v-winrt"
    if deps.is_dir():
        sys.path.append(str(deps))
    dist = ".next-cn06x-dialog" if defense else f".next-cn{code}-build"
    os.environ.update(DEEPTUTOR_NEXT_DIST_DIR=dist, NEXT_TELEMETRY_DISABLED="1")
    from scripts import cn_study_precision as s
    if not defense:
        os.environ.update(DEEPTUTOR_CN_ASSISTANT="0", DEEPTUTOR_MODEL_RUNTIME_MODE="offline_test",
                          CAMPUS_MODEL_STOP="1", DEEPTUTOR_MODEL_LIVE_TEST_AUTHORIZED="0")
        profile = None if args.check else project / "data" / f"student-local-{code}"
        root = s.tutor.prepare("check", tag=tag, offline_root=profile)
    print(tag, root, flush=True)
    if not (root / "seed.done").exists():
        s.tutor.web.seed(root, term=tag)
        s.previous.seed(with_history=False)
        s.extras()
        s.transfer_course()
        (root / "seed.done").touch()
    if args.check:
        from PIL import Image, ImageDraw, ImageFont
        sample = Image.new("RGB", (780, 140), "white")
        font = ImageFont.truetype("msyh.ttc" if os.name == "nt" else "DejaVuSans.ttf", 55)
        ImageDraw.Draw(sample).text((20, 20), "大学生英语四级 2026", font=font, fill="black")
        sample.save(root / "ocr.png")
        if args.home:
            sample.convert("RGB").save(root / "sheet.pdf", save_all=True,
                                       append_images=[Image.new("RGB", (780, 140), "lightblue")])
    from contextlib import ExitStack
    with ExitStack() as stack:
        if args.home:
            from deeptutor.services.cn_study import cet_catalog, cet_sync
            from deeptutor.services.path_service import get_path_service
            feeds = get_path_service().workspace_root / "student_feeds"
            if args.check and not args.verify_public:
                check_inbox(feeds, cet_sync)
            else:
                print("自动检查公开四六级卷目，原卷在打开时从外站获取。", flush=True)
                stack.callback(cet_catalog.start(feeds))
                stack.callback(cet_sync.start(feeds))
                if args.chat:
                    from deeptutor.services.cn_study import contest_live
                    stack.callback(contest_live.start(feeds))
        if defense:
            from deeptutor.services.cn_study import lesson_agents, team_ai
            for module in (lesson_agents, team_ai):
                stack.callback(setattr, module, "provider", module.provider)
                module.provider = client
            print("本机答辩版 · 主页发送消息将使用北京百炼。资料增强默认关闭，请勿输入敏感信息。", flush=True)
        else:
            print("仅限本机，模型已关闭。请勿存放敏感信息。", flush=True)
        s.tutor.web.serve(root, args.check, False, batch=tag, ports=ports, dist_dir=dist,
                          browser_script=project / "web/tests/e2e" / (
                              "student-public.cjs" if args.verify_public else "student.cjs"))


def check_inbox(feeds, sync):
    """Only in disposable browser tests. Never inject simulated releases in the student profile."""
    import json
    inbox = feeds / "cet-inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    source = {"type": "inbox", "name": "模拟测试", "rights": "print", "license": "仅合成测试"}
    (feeds / "cet-sources.json").write_text(json.dumps({"sources": [source]}), "utf-8")
    paper = {"subject": "英语四级", "year": 2012, "month": 6, "paper": 1, "count": 2,
             "published": "2012-06-30T12:00:00+08:00", "status": "published",
             "items": [{"position": i, "kind": "单选", "section": "阅读",
                        "stem": "Synthetic practice " + str(i), "options": ["First","Second"],
                        "answer": "A", "explanation": "合成试卷测试"} for i in (1, 2)]}
    (inbox / "test.json").write_text(json.dumps(paper), "utf-8")
    status = sync.refresh(feeds)
    if status["added"] != 1:
        raise RuntimeError(status)


if __name__ == "__main__":
    main()
