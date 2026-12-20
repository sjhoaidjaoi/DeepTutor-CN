"""06-O local Web. No network model switch. --check uses an isolated synthetic student."""
import argparse
from uuid import uuid4

from scripts import cn_study_tutor as tutor

PORTS = 18981, 18982
SCRIPT = tutor.PROJECT / "docs/agent/evidence/web-06o-1219/browser.cjs"


def seed(*, with_history=True):
    from deeptutor.multi_user.context import get_current_user
    from deeptutor.services.cn_study import course_files, live_study
    from deeptutor.services.cn_study.store import DoubtStore
    from deeptutor.services.path_service import get_path_service
    from deeptutor.services.workspace.context import current_workspace_id

    user = get_current_user()
    store = DoubtStore(get_path_service().get_user_root(),user.id,user.generation,current_workspace_id())
    cid = store.catalog()[0]["id"]
    course_files.upload(store,cid,1,"微积分.md",(tutor.PAGES[2]+"\n"+tutor.PAGES[141]).encode())
    other = store.course_change("",0,"create",dict(course="程序设计",term="秋季"))
    course_files.upload(store,other,1,"算法.md","二分查找要求数组有序，使用左闭右开区间，每次缩小区间。".encode())
    if not with_history:
        return
    task = list(live_study.stream(store,cid,dict(action="ask",question="链式法则怎么用？",minutes=10,
                                                request_id=uuid4().hex)))[-1]["task"]
    for action,answer in (("subjective",""),("submit","外层导数与内层导数相加")):
        task = live_study.command(store,cid,dict(action=action,answer=answer,id=task["id"],
                              revision=task["revision"],request_id=uuid4().hex))
    assert task["correct"] is False


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check",action="store_true")
    check = parser.parse_args().check
    root = tutor.prepare("check" if check else "offline", tag="06-O")
    print("06-O",root,flush=True)
    if check:
        tutor.web.seed(root,term="06-O")
        seed()
    tutor.web.serve(root,check,False,batch="06-O",ports=PORTS,browser_script=SCRIPT)
