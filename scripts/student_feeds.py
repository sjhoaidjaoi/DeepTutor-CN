"""Collect, inspect, then explicitly publish authorized course content."""
import argparse
import json
from pathlib import Path
import time

from deeptutor.services.cn_study.student_feeds import collect, publish
from deeptutor.services.path_service import get_path_service


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("area", choices=["exams", "contests"])
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--sources", type=Path)
    action.add_argument("--approve")
    parser.add_argument("--every", type=int, help="interval in minutes, minimum 15")
    args = parser.parse_args()
    root = get_path_service().workspace_root / "student_feeds"
    if args.approve:
        publish(root, args.area, args.approve)
        print("已发布", args.area)
        return
    while True:
        try:
            sources = json.loads(args.sources.read_text("utf-8-sig"))
            digest = collect(root, args.area, sources)
            print("待审核", root / (args.area + ".review.json"), digest, flush=True)
        except Exception as error:
            print("未发布，采集失败", type(error).__name__, flush=True)
            if not args.every:
                raise SystemExit(1) from None
        if not args.every:
            break
        time.sleep(max(args.every, 15) * 60)


if __name__ == "__main__":
    main()
