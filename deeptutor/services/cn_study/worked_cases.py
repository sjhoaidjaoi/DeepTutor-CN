"""Small, grounded classroom demonstrations. No code, SQL or external tools are invoked."""
from math import inf
import re
from unicodedata import normalize

from . import plan_evidence

_EDGE = re.compile(
    r"(?<![a-zA-Z0-9_])([A-Z])\s*(?:→|->)\s*([A-Z])\s*[:=]\s*(-?\d{1,6})"
    r"(?=$|[\s,。、;.!?，])"
)
_START = r"(?:从|起点(?:为|是|[:：])?|源点(?:为|是|[:：])?)\s*([A-Z])(?![a-zA-Z0-9])"
_END = r"(?:到达?|终点(?:为|是|[:：])?|目标(?:节点|点)?(?:为|是|[:：])?)\s*([A-Z])(?![a-zA-Z0-9])"


def _missing(text):
    return dict(status="missing", text=text, steps=[], verified=False)


def _check(nodes, edges, start, target, path, distance):
    """Independent bounded Bellman-Ford replay, including unreachable targets."""
    best = {v: 0 if v == start else inf for v in nodes}
    for _ in range(len(nodes) - 1):
        previous = best.copy()
        for (u, v), w in edges.items():
            best[v] = min(best[v], previous[u] + w)
    if best[target] != distance:
        return False
    if distance == inf:
        return not path
    return (path[0] == start and path[-1] == target
            and sum(edges.get(pair, inf) for pair in zip(path, path[1:])) == distance)


def _graph(question, ref):
    text = normalize("NFKC", question).replace("\x60", "")
    found = list(_EDGE.finditer(text))
    remaining = _EDGE.sub(" ", text)
    if (not found or re.search(r"→|->|↔|←|无向|双向|\.\d", remaining)
            or re.search(r"\d\.\d", text)):
        return _missing("请用 S→A=2 逐条列出有向边和整数边权，并写明起点和终点。")
    edges = {}
    nodes = set()
    for match in found:
        u, v, value = match.groups()
        if int(value) < 0:
            return _missing("存在负权边，Dijkstra 的前提不满足。请改用允许负权的算法。")
        if (u, v) in edges:
            return _missing(f"{u}→{v} 重复，请先确认这条边的权重。")
        nodes.update((u, v))
        edges[u, v] = int(value)
    if len(nodes) > 12 or len(edges) > 32:
        return _missing("请将课堂例题拆成不超过 12 个节点、32 条边的小图。")
    starts, ends = set(re.findall(_START, remaining)), set(re.findall(_END, remaining))
    if not starts:
        roots = nodes - {v for _, v in edges}
        if roots == {"S"}:
            starts = roots
            assumption = "题目未指定起点，按唯一没有入边的节点 S 演示。"
        else:
            return _missing("请明确起点和终点，例如“从 S 到 T”。")
    else:
        assumption = ""
    if len(starts) != 1 or len(ends) != 1 or not (starts | ends) <= nodes:
        return _missing("请给出图中唯一一对起点和终点，例如“从 S 到 T”。")
    start, target = starts.pop(), ends.pop()
    pending, parent, steps = set(nodes), {}, []
    dist = {v: 0 if v == start else inf for v in nodes}
    while pending:
        u = min(pending, key=lambda v: (dist[v], v))
        if dist[u] == inf:
            break
        pending.remove(u)
        changes = []
        if u != target:
            for (src, v), weight in edges.items():
                if src == u and v in pending and (cost := dist[u] + weight) < dist[v]:
                    changes.append(f"{v}={dist[u]}+{weight}={cost}")
                    dist[v], parent[v] = cost, u
        detail = "；".join(changes) or "没有更短的候选路径"
        if u == target:
            detail = "目标已确定，可以停止。第一次发现目标时仍可能有更短的路径"
        table = "，".join(f"{v}={dist[v] if dist[v] != inf else '∞'}" for v in sorted(nodes))
        steps.append(f"确定 {u} · {detail}。当前距离 {table}。")
        if u == target:
            break
    path = []
    if dist[target] != inf:
        path = [target]
        while path[0] != start:
            path.insert(0, parent[path[0]])
    if not _check(nodes, edges, start, target, path, dist[target]):
        return _missing("路径与独立复算结果不一致，请核对边和方向。")
    result = ("一条最短路为 " + " → ".join(path) + f"，距离为 {dist[target]}。" if path
              else f"从 {start} 到 {target} 不可达，剩余节点的距离均为无穷大。")
    return dict(status="done", text=f"依据 {ref} · {assumption}{result}已用逐边松弛独立复算。",
                steps=steps, verified=True)


def explain(question, sources):
    """Only demonstrate methods actually supported by one of the cited passages."""
    graph = bool(re.search("dijkstra|迪杰斯特拉", question, re.I)
                 and re.search(r"→|->|↔|←", question))
    selection = bool(re.search("选课|名额", question) and re.search("事务|原子更新", question))
    if graph and selection:
        return _missing("请将最短路和并发选课拆开提问，分别核对每题的教材依据。")
    if not graph and not selection:
        return None
    rows = [(i, s["quote"]) for i, s in enumerate(sources, 1)
            if not s.get("formula") and not s["quote"].endswith(("?", "？"))]
    reading = plan_evidence.guided_reading(question, rows)
    if not reading or not reading.evidence:
        return _missing((reading.title if reading else "请补充本课讲义") + "。当前依据不足，暂不下结论。")
    ref = reading.evidence[0]
    if graph:
        result = _graph(question, ref)
        if result["verified"]:
            result["evidence"] = [ref]
        return result
    return dict(
        status="done", evidence=[ref],
        text=(f"依据 {ref} · 以 1 个名额、2 个并发请求为例。下列为示意 SQL，不会执行。\n"
              "UPDATE courses SET remaining = remaining - 1 WHERE id = :course_id AND remaining > 0;\n"
              "影响 1 行才写入选课记录，在同一事务提交后才算成功。影响 0 行则本次未占到名额。"
              "插入失败要回滚整个事务，避免名额被白扣。"),
        steps=["错误交错：甲读到 1，乙也读到 1；两人都写回 0，各插入一条记录，结果超选。",
               "修正：让检查和扣减在同一条更新里完成。甲成功并提交后，乙再判断时已没有余量。",
               "再检验重复请求：给课程和学生的组合加唯一约束，发生冲突时回滚。"],
    )
