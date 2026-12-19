"""Evidence retrieval and conservative chaining over course passages."""
from collections import deque
import re

from . import lesson_agents

# Related vocabulary only retrieves candidates. A connection never implies equivalence.
RELATED = (
    (r"堆空间|动态内存|malloc|归还内存", "内存分配 申请内存 释放内存 free"),
    (r"忘记释放|不归还|没有归还|未释放|忘记回收", "忘记 释放内存 资源回收 内存泄漏"),
    (r"上下文切换|进程切换|切换进程", "上下文 保存 恢复 寄存器 内核栈"),
    (r"拿不到锁|拿锁|mutex|等待锁|互斥量", "互斥锁 获得锁 加锁 持有锁 等待 阻塞"),
    (r"调入|页错误|缺页", "缺页异常 页面 页表 磁盘 内存"),
    (r"梯度下降|随机梯度|sgd", "梯度估计 训练样本 随机抽样 梯度"),
    (r"小批量|mini.?batch", "批量 样本 训练数据 数据批次"),
    (r"拆分|拆开|切成|均分", "划分 分割 切分 分配 拆分"),
    (r"耗费|浪费|开销", "性能 代价 成本"),
    (r"方差|波动程度", "标准差 离散程度 方差"),
    (r"预算约束|收入变化", "消费 购买力 可支配收入"),
)


def _secondary(question, rows, initial):
    """Find a complementary passage or join short, fragmented question anchors.

    The index is request-local. Rare cues must co-occur within the same citation
    boundary. A question and a heading alone cannot supply evidence.
    """
    from collections import Counter
    from math import log
    text=re.sub(r"怎样|如何|为什么|哪些|什么|是否|判断|一个|一把|一种|需要|发生|可以|请问|问题|现在"," ",question)
    keys={w for w in lesson_agents.features(text) if not w.startswith("@")}
    single=re.findall(r"(?<![\u4e00-\u9fff])([\u4e00-\u9fff])(?![\u4e00-\u9fff])",text)
    keys.update(w for w in single if w not in "的是为有吗呢")
    if len(keys)<2:
        return initial
    cues=[{k for k in keys if k in row["quote"].lower()} for row in rows]
    freq=Counter(k for terms in cues for k in terms)
    weights={k:log((1+len(rows))/(1+v)) for k,v in freq.items()}
    def same(a,b):
        return all(a.get(k)==b.get(k) for k in ("ref","section","filename","page","digest"))
    strongest=0
    chosen=None
    for i,row in enumerate(rows):
        if not cues[i] or row.get("formula") or row["quote"].endswith(("?","？")):
            continue
        matches=cues[i].copy()
        neighbors=[row["quote"]]
        for j in (i+1,i+2,i-1):
            if not 0<=j<len(rows) or not same(row,rows[j]) or rows[j].get("formula"):
                continue
            other=rows[j]["quote"]
            if other.endswith(("？","?")) or len(other)+sum(map(len,neighbors))+len(neighbors)>240:
                continue
            matches.update(cues[j])
            neighbors.append(other)
        if len(matches)<2 or (not initial and not any(freq[k]<=len(rows)*.04 and len(k)>1 for k in matches)):
            continue
        combined=" ".join(neighbors)
        if len(re.findall(r"[\u4e00-\u9fff]",combined))<14:
            continue
        value=sum(weights[k] for k in sorted(matches))
        if re.search(r"因此|从而|原因|由于|因为|例如|意味着|定义|包括|称为|即为|指的是|条件|如下|要求|第一|必须",combined):
            value*=1.3
        if not re.search(r"[。；]",combined):
            value*=.65
        if value>strongest:
            chosen=dict(row,score=.04)
            strongest=value
    if not chosen:
        return initial
    return initial[:2]+[chosen]+initial[2:]


def expanded(question,rows):
    initial=primary(question,rows)
    if len(rows)<100 or any(re.search(p,question,re.I) for p,_ in RELATED):
        return initial
    return _secondary(question,rows,initial)


def _concept_passage(question,rows):
    """Locate explanatory prose for relations and short, ambiguous queries.

    A passage must contain a topic cue, or have both a matching section and
    a cue in its body. Related terms are only used for ranking.
    """
    relation=re.search(r"([\u4e00-\u9fff])(?:与|和)([\u4e00-\u9fff])(?:是|有|的|之|什么)",question)
    themes=(
        (r"过拟合|欠拟合|泛化能力",("泛化","过拟合","欠拟合"),("误差","训练","测试","学习","预测")),
        (r"(?:同一|相同).{0,6}(?:GPU|CPU|设备)",("gpu","cpu","设备"),("同一","相同","运算","数据","参数")),
        (r"步幅|步长",("步幅","步长"),("输入","输出","尺寸","形状","大小","高度","宽度","移动","卷积")),
        (r"贝尔曼|价值函数|值函数",("贝尔曼","值函数","价值函数"),("状态","动作","价值","策略","奖励")),
        (r"缩放.*注意力|点积.*缩放",("缩放","点积"),("分布","维度","方差","尺度","注意力")),
        (r"随机梯度|\bsgd\b",("随机梯度","sgd"),("样本","抽样","随机选择","估计","采样")),
    )
    theme=next(((keys,words) for p,keys,words in themes if re.search(p,question,re.I)),None)
    if not relation and not theme:
        return None
    scored=[]
    for row in rows:
        quote=row["quote"].lower()
        if (row.get("formula") or quote.endswith(("？","?")) or "http" in quote or
                len(re.findall(r"[\u4e00-\u9fff]",quote))<10):
            continue
        score=0
        if relation and all(term in quote for term in relation.groups()):
            a,b=relation.groups()
            score=4+int(bool(re.search(f"{a}[和与]{b}|{b}[和与]{a}",quote)))
        if theme:
            keys,words=theme
            title=str(row.get("section") or "").lower()
            direct=any(k in quote for k in keys)
            count=sum(k in quote for k in words)
            if count and (direct or any(k in title for k in keys) and count>=2):
                # Prefer the named concept itself over a related term. A
                # section listing an implementation is weaker than an explanation.
                exact=any(k in question.lower() and k in quote for k in keys)
                score=max(score,count+2*direct+int(exact))
                if "为什么" in question and re.search("由于|因为|导致|方差|原因|从而|以便|要求|应当|所以",quote):
                    score+=1.5
                if "步幅" in question and "输出" in question and "步幅" in title:
                    score+=1
                if any(k in quote for k in ("称为","表示","定义")) and "联系" in question:
                    score+=1
        if score<3:
            continue
        if re.search("因此|由于|从而|为了|如果|因为|可以|通过|必须|要求|减小|增大|例如|意味着",quote):
            score+=.6
        if re.search("。|．|；",quote):
            score+=.2
        scored.append((score,row))
    return [dict(row,score=.05) for _,row in sorted(scored,key=lambda x:-x[0])[:5]]


def candidates(question,rows):
    initial=_ranked(question,rows)
    if len(rows)<100:
        return initial
    extra=_concept_passage(question,rows)
    if not extra:
        return initial
    # Keep lexical precision in the first two positions. Only the evidence
    # assembled from this request can be promoted to the third position.
    return initial[:2]+extra+initial[2:]


def _ranked(question,rows):
    initial=primary(question,rows)
    if len(rows)<100 or any(re.search(p,question,re.I) for p,_ in RELATED):
        return initial
    # Preserve strong lexical candidates. A list question may need evidence
    # from the beginning of an enumeration rather than a second mention.
    if initial and not re.search("哪些|几种|哪几类|列举",question):
        return initial
    if not initial:
        # Sparse boolean questions can be supported by two adjacent anchors.
        # A generic fragment such as “的热” cannot establish topic relevance.
        if not re.search("是否|可否|能否|有没有",question):
            return []
    return _secondary(question,rows,initial)


def primary(question,rows):
    """Retrieve lexical and related candidates, reserving room for both."""
    base=lesson_agents.search(question,rows)
    if len(rows)<100:
        return base
    related=[terms for pattern,terms in RELATED if re.search(pattern,question,re.I)]
    query=set(lesson_agents.features(question))
    terms=set(re.findall(r"[a-z]{3,}",question.lower()))
    def order(items):
        def score(r):
            text=r["quote"]
            # Downrank boilerplate, code and repeated section titles in explanatory questions.
            prose=len(re.findall(r"[\u4e00-\u9fff]",text))
            if prose<8 or "https://" in text or re.match(r"^(?:第\s*\d+\s*章|https?://|\d+\s+\w+\s+[%($])",text):
                return r["score"]*.18
            # Preserve technical qualifiers when related terms are more frequent.
            words=set(re.findall(r"[a-z]{3,}",(text+" "+str(r.get("section") or "")).lower()))
            multiplier=1.5 if terms & words else 1
            if any(k in question for k in ("为什么","如何","怎样","什么","为何")):
                return r["score"]*multiplier*(1.12 if prose>=24 else .82)
            return r["score"]*multiplier
        return sorted(items[:60],key=score,reverse=True)
    if not related:
        return base
    extra=order(lesson_agents.search(question+" "+" ".join(related),rows))
    selected=order(base)
    if not selected:
        return []
    # Require an original anchor in the same page, section or paragraph.
    refs={(r["ref"],r.get("section")) for r in selected[:12]}
    extra=[r for r in extra if ((r["ref"],r.get("section")) in refs
            or (set(lesson_agents.features(r["quote"])) & query)
            or any(re.search(p,question,re.I) and re.search(p,r["quote"],re.I) for p,_ in RELATED))]
    # The third slot prioritizes a passage adding a missing technical detail.
    context={word for group in related for word in group.split() if word not in question}
    details=sorted(extra[:45],key=lambda r:sum(w in r["quote"] for w in context)
                   +int(any(t in r["quote"].lower() for t in terms)),reverse=True)
    return selected[:1]+extra[:1]+details[:1]+selected[1:2]+extra[1:5]+selected[2:]


def _clean(text):
    return re.sub(r"\s+","",text).strip("「」“”。，？?！!")


def inference(question,sources,pair):
    """Bounded forward inference for explicit premises, never invert implications."""
    request=re.search(r"(?:已知|假设|给定)([^，。；？]{2,65})[，。；]\s*(?:请)?(?:讲解|分析|说明)?(?:是否|能否|可以|可否)?(?:推出|推断|得出)([^。？?；]{2,65})",question)
    if not request:
        return None
    start,target=map(_clean,request.groups())
    graph={}
    for i,row in enumerate(sources,1):
        for sentence in re.split(r"[。；\n]",row["quote"]):
            rule=pair(sentence.strip())
            if not rule:
                continue
            premise,consequence=map(_clean,rule)
            if re.search("可能|大概|通常|有时|除非|或者|不一定",premise+consequence):
                continue
            graph.setdefault(premise,[]).append((consequence,i))
    paths=deque([(start,[])])
    seen={start}
    reached={}
    while paths:
        fact,path=paths.popleft()
        if len(path)>=4:
            continue
        for derived,idx in graph.get(fact,[]):
            if derived in seen:
                continue
            seen.add(derived)
            proof=path+[(fact,derived,idx)]
            reached[derived]=proof
            paths.append((derived,proof))
    conflicts=[]
    for term in sorted(seen):
        positive=re.sub(r"不会|没有|不能|并非|不再|未曾|不|未","",term,count=1)
        if positive!=term and positive in seen:
            conflicts=[i for t in (positive,term) for _,_,i in reached.get(t,[])]
            break
    if target not in reached or conflicts:
        return dict(status="missing",text="仅凭现有教材不能推出该结论。请核对缺失的前提和矛盾条件。",
                    steps=["先写下已知条件，再逐条查找前提完全一致的规则。不能倒用原命题。"],evidence=conflicts)
    proof=reached[target]
    return dict(status="done",text="根据题设和教材，可以沿以下路径推出结论。"+
                " → ".join([start]+[v for _,v,_ in proof]),
                steps=[f"依据 {i}，由「{a}」可推出「{b}」。" for a,b,i in proof]+
                      ["反向推理需要额外依据。缺少条件时先停止推断。"],
                evidence=[i for _,_,i in proof])
