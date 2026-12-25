"""Isolated local demo. Start with python -m scripts.defense_stage11."""
import argparse
import os
import socket
import threading
import time
import webbrowser
from urllib.request import build_opener, ProxyHandler

from scripts import cn_study_precision as study

DIST = ".next-cn11-stage"
NOTES = """# 微观经济学
机会成本是指选择一个方案时放弃的其他方案中的最高收益。
边际成本是指多生产一单位产品所引起的总成本增量。
固定成本是指在一定范围内不随产量变化而变化的成本。
"""


def prepare_material():
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.services.cn_study import course_files
    from deeptutor.services.cn_study.store import DoubtStore
    from deeptutor.services.path_service import get_path_service
    from deeptutor.services.workspace.context import current_workspace_id

    user = get_current_user()
    store = DoubtStore(get_path_service().get_user_root(), user.id, user.generation, current_workspace_id())
    course = store.catalog()[0]
    course_files.upload(store, course["id"], course["revision"], "微观经济学 三种成本.md", NOTES.encode())
    study.transfer_course()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()
    ports = (19059, 19060) if args.verify else (19061, 19062)
    for port in ports:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", port))
    os.environ.update(DEEPTUTOR_CN_SKIP_OPEN="1", NEXT_PUBLIC_CN_CHAT_HOME="1",
                      DEEPTUTOR_CN_LIVE_STUDY="1", DEEPTUTOR_CN_EXTRACT="1",
                      NEXT_PUBLIC_CN_HOME="1", DEEPTUTOR_NEXT_DIST_DIR=DIST)
    root = study.tutor.prepare("check", tag="stage11")
    study.tutor.web.seed(root, term="06-X")
    if args.verify:
        study.previous.seed(with_history=False)
        study.extras()
        study.transfer_course()
        # Draft handoff regression only. The user-facing demo has no model provider.
        from deeptutor.services.cn_study import lesson_agents

        class DraftOnly:
            personal = True
            chat_model = "draft-only"

            def chat_reply(self, *args, **kwargs):
                raise AssertionError("network model disabled")

        lesson_agents.provider = DraftOnly()
    else:
        prepare_material()
        if not args.quiet:
            threading.Thread(target=open_when_ready, daemon=True).start()
    print("演练库", root, flush=True)
    study.tutor.web.serve(
        root, args.verify, False, batch="06-X", ports=ports, dist_dir=DIST,
        browser_script=study.tutor.PROJECT / "web/tests/e2e/smart-selftest.cjs",
    )


def open_when_ready():
    url = "http://127.0.0.1:19062/learning/practice?dt_workspace=#closebook"
    opener = build_opener(ProxyHandler({}))
    for _ in range(80):
        time.sleep(1)
        try:
            with opener.open(url, timeout=2) as response:
                if response.status == 200:
                    webbrowser.open(url)
                    return
        except OSError:
            continue


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass

