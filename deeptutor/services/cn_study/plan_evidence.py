"""Bind a study action to numbered, already validated passages in one course."""

from dataclasses import dataclass
import re

from . import disciplines

_BINARY = re.compile(r"二分(?:查找|搜索)|折半查找|binary search", re.I)
_STACK = re.compile(r"出栈|栈顶|空栈|后进先出|先入后出|栈的弹出|pop\b", re.I)
_ORDER = re.compile(
    r"(?:依赖|要求|需要|必须|确保|适用于|建立在|基于|前提|条件|先将|先把|保持|仅在|在)[^，。；！？]{0,12}"
    r"(?:有序|已排(?:好)?序|升序|降序|单调|排序)|"
    r"(?:有序|已排(?:好)?序|升序|降序)[^，。；！？]{0,12}(?:前提|条件|才能|方可)"
)
_NARROW = re.compile(r"(?:缩小|折半|减半|收窄|缩短).{0,5}(?:区间|范围)|"
                     r"(?:区间|范围).{0,6}(?:缩小|减半|折半|收窄)|排除.{0,4}一半")
_NONEMPTY = re.compile(r"(?:非空|不为空|不空|有元素).{0,10}(?:出栈|弹出|pop)|"
                       r"(?:出栈|弹出|pop).{0,12}(?:非空|不为空|不空|不能为空|不得为空)|"
                       r"(?<!非)空栈.{0,5}(?:不能|禁止|不可|不允许).{0,5}(?:出栈|弹出)|"
                       r"(?<!非)空栈.{0,6}(?:弹出|出栈).{0,6}(?:失败|下溢|报错|返回空)", re.I)
_UNSAFE = re.compile(r"无需|不必|不要求|不需要|并非|不依赖|无须|不保证|错误说法|"
                     r"(?<!非)空栈(?:也|仍)?(?:能|允许|可以)(?:直接)?(?:弹出|出栈)|"
                     r"说法是错误|不成立|说法有误|不是必须|无需排序|不一定|不正确|不需有序|不(?:用|是)有序")


@dataclass(frozen=True)
class Advice:
    topic: str
    title: str
    evidence: tuple[int, ...] = ()
    goal: str = ""
    focus: str | None = None
    gap: str = ""


def conflict_pair(sources):
    """Detect opposite order requirements even if the prerequisite is paraphrased."""
    positive = negative = None
    for row in sources:
        text = row["quote"]
        if not _BINARY.search(text) or text.endswith(("？", "?")):
            continue
        if _UNSAFE.search(text) and re.search("有序|排序|无序", text):
            negative = row
        elif _ORDER.search(text):
            positive = row
        if positive and negative:
            return [positive, negative]
    return []


def prioritize(question, matches):
    """Promote conditions over headings before truncating within a course."""
    binary, stack = _BINARY.search(question), _STACK.search(question)
    if not (binary or stack):
        return matches

    def quality(row):
        quote = row["quote"]
        if binary and _BINARY.search(quote):
            if _UNSAFE.search(quote) or _ORDER.search(quote):
                return 2
            return int(bool(_NARROW.search(quote)))
        if stack and _STACK.search(quote) and (_NONEMPTY.search(quote) or _UNSAFE.search(quote)):
            return 2
        return 0

    # Reorder algorithm hits in their own positions. Leave other subjects in place.
    def related(row):
        return (binary and _BINARY.search(row["quote"])) or (stack and _STACK.search(row["quote"]))

    ranked = iter(sorted(filter(related, matches), key=quality, reverse=True))
    return [next(ranked) if related(row) else row for row in matches]


def _binary(rows):
    ordered, narrow = [], []
    for number, quote in rows:
        if _UNSAFE.search(quote) or re.search(r"无序.{0,8}(?:也能|也可|也适用)", quote):
            return Advice("二分查找", "核对二分查找的适用条件，补充可靠的教材说明", gap="存在相反或不确定的表述")
        for sentence in re.split(r"[。；;！？?!]", quote):
            if not _BINARY.search(sentence):
                continue
            if _ORDER.search(sentence):
                ordered.append(number)
            if _NARROW.search(sentence):
                narrow.append(number)
    if not ordered:
        return Advice("二分查找", "补充二分查找对数据顺序的要求，再判断能否使用", gap="缺少适用前提")
    action = "解释为什么需要有序数据，举一个乱序反例"
    if not narrow:
        return Advice("二分查找", action, (ordered[0],), "binary", gap="请补充如何缩小查找区间的原文")
    refs = tuple(dict.fromkeys([ordered[0], narrow[0]]))
    return Advice("二分查找", "检查序列是否有序，再在 [1, 3, 5, 7, 9] 中查找 7，逐轮写出缩小后的区间",
                  refs, "binary")


def _stack(rows):
    if any(_UNSAFE.search(q) for _, q in rows):
        return Advice("出栈条件", "核对出栈限制并补充可靠的教材说明", gap="存在相反或不确定的表述")
    for number, quote in rows:
        if _NONEMPTY.search(quote):
            return Advice("出栈条件", "判断栈是否非空，分别说明空栈与只有一个元素时能否出栈",
                          (number,), "stack", "pop")
    return Advice("出栈条件", "补充允许出栈的条件，再对比两个边界例子", gap="仅凭操作顺序无法确定出栈条件")


# These topics support guided reading only. They have no reviewed C1 item
# or planner goal, so never redirect the learner to an unrelated exercise.
_GRAPH = re.compile(r"Dijkstra|迪杰斯特拉|最短路", re.I)
_TRANSACTION = re.compile(r"原子更新|并发(?:事务|更新)|事务.{0,18}(?:读|写|扣减)|超额选课")


def guided_reading(question, rows):
    if _GRAPH.search(question):
        topic = "最短路"
        patterns = (r"(?i:Dijkstra)|迪杰斯特拉", r"非负(?:边)?权|权重非负|正权|权重均为正",
                    r"(?:距离|代价)最小|最小(?:的)?(?:距离|代价)", r"松弛|更新距离",
                    r"(?:目标|终点).{0,10}(?:确定|出队|取出).{0,10}(?:结束|停止|终止)")
        contrary = re.compile(
            r"(?:Dijkstra|迪杰斯特拉).{0,18}(?:不适用于非负权|(?<!不)(?:允许负权边|适用于负权图)|"
            r"(?:第一次|首次)发现目标(?:节点)?(?:就|即)?(?:可以|可|能)?(?:停止|结束))", re.I
        )
        action = "逐轮记录确定的节点和松弛后的距离，对照教材说明何时能停止"
        missing = "核对边权限制、选点和松弛规则，补充到达目标的停止条件"
    elif _TRANSACTION.search(question):
        topic = "并发更新"
        patterns = (_TRANSACTION, r"并发|事务", r"原子更新|条件更新",
                    r"大于(?:零|0)|> *0|余量充足", r"(?:影响|更新).{0,5}行数.{0,5}(?:一|1)")
        contrary = re.compile(
            r"(?:选课|扣减|原子更新).{0,20}(?:影响|更新)(?:行数)?\s*(?:为|是|=)?\s*(?:0|零)"
            r"(?:行)?\s*(?:也|仍)?(?:算|表示|代表|说明|即为)成功"
        )
        action = "画出两个事务的读写顺序，再写带余量条件的更新，对照受影响行数判断成功与否"
        missing = "补充并发读写、更新条件和成功判据，再推演两次操作"
    else:
        return None
    # Check all matching passages before accepting the first complete explanation.
    supported = disputed = None
    for n, quote in rows:
        if contrary.search(quote):
            disputed = n
            continue
        if _UNSAFE.search(quote) or re.search(
            r"不能停止|不能结束|不代表成功|不能判断成功|不适用于非负权|不应松弛|禁止松弛|不能松弛|不应更新", quote
        ):
            continue
        if supported is None and all(re.search(pattern, quote) for pattern in patterns):
            supported = n
    if disputed is not None:
        where = f"材料 {supported} 和 {disputed}" if supported else f"材料 {disputed} 与该方法的条件"
        return Advice(topic, f"{where}存在矛盾，请先核对原文", gap="教材说法冲突")
    if supported is not None:
        return Advice(topic, action, (supported,))
    return Advice(topic, missing, gap="未找到能核实上述步骤的本课依据")


def advise(question, indexed, focus, conflict):
    """Never borrow another course's premise, even when filenames coincide."""
    if conflict:
        return Advice("教材核对", "核对本课说法与适用条件，补充一致的材料", gap="教材说法冲突")
    rows = [(n, s["quote"]) for n, s in indexed if not s.get("formula")
            and not s["quote"].endswith(("？", "?"))]
    if not rows:
        return Advice("资料待补充", "补充本课定义或例题后重新生成方案", gap="缺少可核对的教材原文")
    # A question can mention both subjects. Use the best local hit to break ties.
    for _, quote in rows:
        if _BINARY.search(question) and _BINARY.search(quote):
            return _binary([(n, q) for n, q in rows if _BINARY.search(q)])
        if _STACK.search(question) and _STACK.search(quote):
            return _stack([(n, q) for n, q in rows if _STACK.search(q)])
    guided = guided_reading(question, rows)
    if guided:
        return guided
    if focus:
        for n, quote in rows:
            if disciplines.match(quote) == focus:
                return Advice("", "", (n,), focus=focus)
    if _BINARY.search(question) or _STACK.search(question):
        return Advice("资料待补充", "补充对应算法的适用条件，再生成练习", gap="本课未找到对应的算法依据")
    for _, quote in rows:
        if _BINARY.search(quote):
            return _binary([(n, q) for n, q in rows if _BINARY.search(q)])
        if _STACK.search(quote):
            return _stack([(n, q) for n, q in rows if _STACK.search(q)])
    return Advice("教材回读", "补充本课知识点的定义和适用条件，再安排专项练习", gap="暂未匹配到可练习的知识点")
