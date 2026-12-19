"""Small, inspectable short-answer rubrics. Student input is never evaluated or sent."""
import re
from unicodedata import normalize

# Two bounded variants per skill. Change the parameters, never grade the worked example.
PROBLEMS = {
    "energy": (
        ("质量为 4 kg，速度为 -3 m/s。列式求动能，写明单位。",18,
         r"(?:0?\.5|1/2|½)\*4\*\(-3\)\^2|4\*\(-3\)\^2/2|4/2\*\(-3\)\^2",
         "动能为质量与速度平方乘积的一半，0.5×4×(-3)²=18 J。"),
        ("质量为 2 kg，速度为 -4 m/s。列式求动能，写明单位。",16,
         r"(?:0?\.5|1/2|½)\*2\*\(-4\)\^2|2\*\(-4\)\^2/2",
         "动能为 0.5×2×(-4)²=16 J。")),
    "chain": (
        ("设 f(x)=(4x+1)²，写出链式求导的计算过程并求 x=1 处的导数。",40,
         r"2\*(?:5|\(4\*1\+1\))\*4|4\*2\*5|2\(4\*1\+1\)\*4",
         "代入后内层为 5，内层导数为 4。外层导数与内层导数相乘，2×5×4=40。"),
        ("设 f(x)=(2x+2)²，列式求 x=2 处的导数。",24,
         r"2\*(?:6|\(2\*2\+2\))\*2", "内层的值为 6，导数为 2，故 2×6×2=24。")),
    "entry": (
        ("左矩阵第一行为 (2,3)，右矩阵第二列为 (4,5) 的转置。列式求乘积第一行第二列。",23,
         r"2\*4\+3\*5|3\*5\+2\*4","行列对应元素相乘再求和，2×4+3×5=23。"),
        ("左矩阵第一行为 (1,3)，右矩阵第二列为 (2,4) 的转置。列式求乘积第一行第二列。",14,
         r"1\*2\+3\*4|3\*4\+1\*2","对应相乘再相加，1×2+3×4=14。")),
}

# Prompt, independent reference, contradictions, marking criteria.
_REST = r"(?:零速|静止|速度(?:为|等于|是|=)?(?:零|0(?![.\d]))|v=0(?![.\d]))(?:时|下|的情况下)?[,，则 ]{0,2}动能(?:仍然|还是|仍|却|也)?"
_ZERO = r"(?:零|0(?:\.0+)?)(?![.\d])"
_REST_ERROR = _REST + r"(?:(?:不为|不等于|大于|小于|[<>≠])(?:零|0)|(?:为|是|等于|=)?(?:正|负|[-+]?(?:[1-9]\d*|0\.0*[1-9])))"


def zero_boundary(answer):
    text = re.sub(r"\s+", "", normalize("NFKC", answer).lower())
    return bool(re.search(_REST + r"(?:为|等于|是|=)" + _ZERO, text)
                and not re.search(_REST_ERROR, text))


CONCEPTS = {
    "chain": ("用自己的话说明复合函数的求导顺序和两个导数之间的关系。",
              "先对外层求导，保留内层表达式，再乘以内层对原变量的导数。",
              r"相加|相除|不.{0,5}乘|不用.{0,5}内|只需.{0,3}外|漏掉内",
              (("外层求导",r"(外层|外函数).{0,5}(求导|导数)"),
               ("内层求导",r"(内层|内函数|里面函数).{0,5}(求导|导数|变化率)"),
               ("两项相乘",r"相乘|乘以|乘上|乘内|乘里面|乘积|×"))),
    "stack": ("栈顶如何变化？说明入栈、出栈的位置和取出顺序。",
              "从栈顶压入，也从栈顶弹出。最后放入的元素最先取出。",
              r"先进先出|先入先出|从栈底|不在栈顶|不是后进",
              (("操作位置",r"栈顶|顶端"),("进出操作",r"(入栈|压入).{0,20}(出栈|弹出)"),
               ("后进先出",r"后进先出|先入后出|后入先出|最后.{0,8}先(出|取)"))),
    "energy": ("速度为负时动能会不会为负？说明原因和零速边界。",
               "速度平方非负，质量为正时动能非负。速度等于零时动能也等于零。",
               r"恒正|一定为正|必为正|动能为负|平方是负|动能小于零|(?:零速|速度.{0,3}[0零]).{0,12}动能(?:仍然|还是|仍|却|也)?(?:不为|不等于|大于|小于)[0零]",
               (("速度平方",r"速度.{0,4}平方|v\^2"),("非负性",r"非负|不会为负|不小于零|不能为负"),
                ("速度为零时动能为零",_REST + r"(?:为|等于|是|=)" + _ZERO))),
    "entry": ("如何计算矩阵乘积的一个指定元素？说明位置选择与运算。",
              "取左矩阵的一行与右矩阵的一列，对应相乘再求和。",
              r"左.{0,5}列.{0,6}右.{0,5}行|不相乘|不求和|(?:不必|无需|不用|不需|不)(?:相加|求和|累加)",
              (("左行右列",r"左.{0,8}行.{0,8}右.{0,8}列"),("对应相乘",r"相乘|乘积|点积"),
               ("求和",r"求和|相加|加起来|累加|点积"))),
    "binary": ("请解释二分查找的前提、比较方式和区间变化。",
               "有序数组中比较目标与中间元素，每轮排除不可能的一半。",
               r"不需要有序|无需排序|无序也|不能缩小",
               (("有序",r"有序|排好序"),("中点比较",r"(中点|中间).{0,8}(比|大小)|比.{0,6}中"),
                ("缩小区间",r"一半|缩小|折半|排除"))),
}


def prepare(t):
    check = t.get("calculation")
    if check and check["skill"] in PROBLEMS:
        skill=check["skill"]
        variant=int(PROBLEMS[skill][0][1]==check["value"])
        return dict(skill=skill,variant=variant,prompt=PROBLEMS[skill][variant][0])
    text=t["source"]["quote"]
    for skill, keyword in (("chain","链式法则"),("energy","动能"),("entry","矩阵乘"),
                           ("stack","栈"),("binary","二分查找")):
        if keyword in text:
            return dict(skill=skill,prompt=CONCEPTS[skill][0])
    return dict(skill="self",prompt="用自己的话说明这段教材的核心观点，写出适用条件并举例。")


def _numeric(skill, variant, text):
    _, value, method, reference = PROBLEMS[skill][variant]
    # Full result tokens only. Never guess from digits appearing in work.
    final=re.search(r"(?:^|=|得|为|是|:)(-?\d+(?:\.0+)?)(焦耳|j|牛顿|n|瓦特|w)?[。.]?$",text)
    if not final or re.search(r"或|也许|不确定|不是|≠|[?？]",text):
        return "review",[],reference
    body=text[:final.start()]
    if re.search(r"(?:答案|结果|动能)?(?:为|是|=|:)-?\d+(?:\.\d+)?(?:焦耳|j|牛顿|n)?[，,。;]",body):
        return "review",[],reference
    expression=body.rsplit("=",1)[-1]
    matched=bool(re.fullmatch(method,expression))
    items=[("写出带参数的完整列式",matched),("最后的数值",float(final[1])==value)]
    if skill=="energy":
        items.append(("动能的单位为焦耳",final[2] in ("j","焦耳")))
    wrong_unit=final[2] and (skill!="energy" or not items[-1][1])
    if not items[1][1] or wrong_unit:
        return "conflict",items,reference
    return ("pass" if all(ok for _,ok in items) else "partial"),items,reference


def grade(t,answer):
    exercise=t["exercise"]
    skill=exercise["skill"]
    text=normalize("NFKC",answer.replace("²","^2")).lower().replace("−","-")
    text=re.sub(r"\s+","",text)
    if "variant" in exercise:
        level,items,reference=_numeric(skill,exercise["variant"],text.replace("×","*").replace("·","*"))
    elif skill in CONCEPTS:
        _,reference,conflicts,criteria=CONCEPTS[skill]
        if skill=="chain":
            if re.search("相乘|乘积|乘以|×", text):
                text=re.sub(r"(?:不能|不可以|不可|不应|不要|并非)(?:把|将)?(?:两个导数|二者|两者)?(?:相加|相除)", "", text)
            # Remove only an explicitly rejected operation, not an unresolved alternative.
            text=re.sub(r"(?:不能|不可|不应|不是)(?:把|将)?(?:两个导数|二者|两者)?(?:相加|相除)[,，;；]?(?=而是|应|要|正确|需)","",text)
        if skill=="energy":
            text=text.replace("动能不会为负","动能非负")
            text=text.replace("动能不能为负","动能非负")
        items=[(k,bool(re.search(p,text))) for k,p in criteria]
        if skill == "energy":
            items[-1] = (items[-1][0], zero_boundary(text))
            conflicts += "|" + _REST_ERROR
        count=sum(ok for _,ok in items)
        if re.search(r"[?？]|不确定|也许",text):
            level="review"
        elif re.search(conflicts,text):
            level="conflict"
            if skill=="energy" and re.search(r"(?:零速|速度.{0,3}[0零]).{0,12}动能(?:仍然|还是|仍|却|也)?(?:不为|不等于|大于|小于)[0零]",text):
                items[-1]=(items[-1][0],False)
            items.append(("与参考关系一致",False))
        elif re.search(r"不是|并非|不必|不用|无需|未必|不一定|错误|错的|不正确|不成立|不对|[?？]",text):
            level="review"
        else:
            level="pass" if count==len(items) else "partial" if count else "review"
    else:
        level,items,reference="review",[],t["source"]["quote"]
    missing=next((k for k,ok in items if not ok),"关键关系")
    guidance={"pass":"合上资料，换一个条件检验自己的结论。",
              "partial":f"补充或换一种写法说明「{missing}」，再核对答案。",
              "conflict":f"先对照参考思路检查「{missing}」，再独立重做。",
              "review":"当前规则无法可靠判断，请对照原文或请老师复核。本次不记错。"}
    return dict(level=level,reference=reference,next=guidance[level],round=t["round"],
                items=[dict(label=k,met=ok) for k,ok in items])


def plan(t,feedback):
    n=t["minutes"]
    review=max(1,n//(2 if feedback["level"]=="conflict" else 3))
    read=max(1,n//4)
    middle="换一组条件再验证" if feedback["level"]=="pass" else "合上原文重写推理"
    return [dict(title="回看题目条件与教材依据",minutes=read),
            dict(title=middle,minutes=n-read-review),dict(title=feedback["next"],minutes=review)]
