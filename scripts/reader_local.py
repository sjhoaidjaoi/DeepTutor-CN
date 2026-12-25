"""Local, offline course reading demo. No writes to the personal or stage11 stores."""
import argparse
import os
import socket
import threading
import time
import webbrowser
from urllib.request import build_opener, ProxyHandler

from scripts import cn_study_precision as study

DIST = ".next-cn13-reader"
URL = "http://127.0.0.1:19066/learning/practice?dt_workspace=#closebook?reader=1"


def handout():
    import pymupdf
    lessons = [
        ("选择的代价", "机会成本是指选择一个方案时放弃的其他方案中的最高收益。",
         "周末有三小时空闲，你选择去图书馆。", "如果去兼职可以赚 90 元，帮忙整理资料可以赚 60 元。",
         "两项工作无法同时完成，放弃的最佳选择是兼职。", "例题 1　这次选择的机会成本是多少？"),
        ("多生产一件", "边际成本是指多生产一单位产品所引起的总成本增量。",
         "打印店接到一笔额外订单。", "印 100 份需要 120 元，印 101 份需要 121 元。",
         "多印一份的增量是 1 元。", "例题 2　如何区分边际成本与平均成本？"),
        ("产量与成本", "固定成本是指在一定范围内不随产量变化而变化的成本。",
         "打印店本月需支付商铺租金。", "每月租金为 3000 元，印量增加时纸张消耗也会增加。",
         "在合同期内，租金总额不随印量改变。", "例题 3　纸张费用属于固定成本吗？"),
    ]
    with pymupdf.open() as doc:
        for i, (title, definition, intro, example, detail, exercise) in enumerate(lessons, 1):
            page = doc.new_page(width=560, height=605)
            def line(y, value, size=16, color=(.13,.21,.3)):
                page.insert_text((36, y), value, fontsize=size, fontname="china-s", color=color)
            blue = (.12,.34,.74)
            line(53, "微观经济学    /    成本与选择", 14, blue)
            line(119, title, 29)
            line(180, definition, 15, blue)
            line(252, "课堂案例", 18)
            line(294, intro)
            line(331, example)
            line(368, detail)
            line(454, exercise, 17, blue)
            line(556, "自主学习讲义    /    先找到条件，再解释你的选择。", 12)
        return doc.tobytes()


def prepare():
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.services.cn_study import course_files
    from deeptutor.services.cn_study.store import DoubtStore
    from deeptutor.services.path_service import get_path_service
    from deeptutor.services.workspace.context import current_workspace_id
    user = get_current_user()
    store = DoubtStore(get_path_service().get_user_root(), user.id, user.generation, current_workspace_id())
    course = store.catalog()[0]
    course_files.upload(store, course["id"], course["revision"], "成本与选择.pdf", handout())


def open_when_ready():
    opener = build_opener(ProxyHandler({}))
    for _ in range(60):
        time.sleep(1)
        try:
            with opener.open(URL, timeout=2) as response:
                if response.status == 200:
                    webbrowser.open(URL)
                    return
        except OSError:
            pass


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--verify-reader", action="store_true")
    args = parser.parse_args()
    ports = (19063, 19064) if args.verify_reader else (19065, 19066)
    for port in ports:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", port))
    os.environ.update(DEEPTUTOR_CN_SKIP_OPEN="1", NEXT_PUBLIC_CN_CHAT_HOME="1",
                      DEEPTUTOR_CN_LIVE_STUDY="1", DEEPTUTOR_CN_EXTRACT="1",
                      NEXT_PUBLIC_CN_HOME="1", DEEPTUTOR_NEXT_DIST_DIR=DIST)
    library = None if args.verify_reader else study.tutor.PROJECT / "data" / "student-reader-13"
    root = study.tutor.prepare("check", tag="reader13", offline_root=library)
    study.tutor.web.seed(root, term="研读")
    if not (root/"reader-seeded").exists():
        prepare()
        (root/"reader-seeded").touch()
    if not args.quiet and not args.verify_reader:
        threading.Thread(target=open_when_ready, daemon=True).start()
    print("本机研读", root, flush=True)
    study.tutor.web.serve(root, args.verify_reader, False, batch="06-X", ports=ports, dist_dir=DIST,
        browser_script=study.tutor.PROJECT / "web/tests/e2e/reader.cjs")


if __name__ == "__main__":
    main()
