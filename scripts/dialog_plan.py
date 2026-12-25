"""Local deterministic course chat routes."""
from typing import NamedTuple
import re
from fractions import Fraction
from scripts.answer_math import calculation, exact


class Plan(NamedTuple):
    intent: str
    lead: str
    tasks: tuple = ()


def linear(question):
    """Only full ax+b=c requests. Do not override method or hint requests."""
    text = re.sub(r"\s+", "", question).replace("−", "-")
    m = re.fullmatch(
        r"(?:请|已知|解|求解|方程|一元一次方程|[:：])*"
        r"([+-]?(?:\d{1,12})?)([a-zA-Z])([+-]\d{1,12})?=(-?\d{1,12})"
        r"(?:[，,。？?]|求解|解方程|并|逐步|代入|验算|详细|给出|解题|过程|步骤)*", text)
    if not m:
        return
    coeff, x, offset, target = m.groups()
    a = int(coeff+"1" if coeff in {"", "+", "-"} else coeff)
    b, c = int(offset or 0), int(target)
    if not a:
        return
    value = Fraction(c-b, a)
    if a*value+b != c:
        return
    sign = "+" if b >= 0 else "-"
    steps = [f"原方程为 {coeff}{x}{offset or ''} = {c}。"]
    if b:
        op = "减去" if b > 0 else "加上"
        steps.append(f"两边同时{op} {abs(b)}，消去常数项，得到 {coeff}{x} = {c-b}。")
    if a != 1:
        steps.append(f"两边同除以 {a}，得到 {x} = ({c-b}) ÷ ({a}) = {value}。")
    steps.append(f"代回验算：{a} × ({value}) {sign} {abs(b)} = {c}，等于右边。")
    return dict(answer="\n\n".join(steps)+f"\n\n所以 **{x} = {value}**。",
                roles=["本机精确求解 · 代回验算"], verified=f"{x}={value}")


def arithmetic(question):
    if "=" in question:
        result = linear(question)
        if result:
            return result
    m = re.fullmatch(r"\s*(?:请)?(?:求值|计算|求|算出)?[：:\s]*([0-9(（+−\-][0-9. ()（）+×*÷/^−\-]*)[=？?。\s]*", question)
    if not m or not re.search(r"[\d)）]\s*[-+×*÷/^−]", m[1]):
        return
    value = calculation(m[1])
    if value is None:
        return
    steps = []
    exact(m[1], steps)
    return dict(answer=f"原式　{m[1].strip()}\n\n" + "\n".join(steps) +
                f"\n\n精确结果为 **{value}**。", roles=["本机有理数精确计算"],
                verified=m[1] + "=" + value)


def refers_back(packet):
    return bool(packet.get("history") and not packet["topic"] and re.search(
        r"继续|刚才|改为|改成|换成|重新算|重算|其余不变|上面|前面|上[一轮次]|^为什么(?:这么|这样|是|呢|[?？]|$)|这一步|这道题|^详细|第.{1,3}[问步]|换个|没懂|再讲|展开|怎么得",
        packet["question"].strip()))


def _plan(packet):
    q = packet["question"].strip()
    text = q + "\n" + packet["topic"]
    history = packet.get("history") or []
    if refers_back(packet):
        last = history[-1]
        text += "\n" + last["question"] + "\n" + last["topic"]
    if packet.get("graph"):
        return Plan("图论", "核算")
    if re.search(r"翻译|译成|润色|改写|作文|写一[份封篇]|文案|措辞|语法|校对|translate", q, re.I):
        return Plan("语言表达", "豆包", (("千问","提取术语、原意、语气及不可改动的数据，标注歧义"),))
    if re.search(r"代码|编程|报错|程序|调试|算法|python|javascript|java\b|c\+\+|sql\b|traceback|def \w+\(", text, re.I):
        return Plan("编程", "DeepSeek", (("千问","核对输入输出约束，提出最小失败用例和边界测试，不写完整代码"),))
    if refers_back(packet) and re.search(r"为什么|怎么理解|为何", q) and re.search(r"一句话|简短|只解释",q) and not re.search("重算|改为|验算|算错",q):
        return Plan("追问解释","千问")
    if (not history and not packet["image"] and not packet["quotes"]
            and re.fullmatch(r"(?:一个)?物体(?:运动|行驶)了?\s*\d+(?:\.\d+)?\s*(?:秒|分钟|小时|s)[，,。 ]*求(?:它的)?位移[。?？]?",q)):
        return Plan("条件不足","本机")
    if re.search(r"限量试剂|摩尔质量|化学计量|物质的量|\d\s*mol\b",text,re.I):
        return Plan("化学计量","核算")
    if re.search(r"摩擦力|加速度|位移|合外力|初速度|末速度|匀速|电阻|电压|功率|动能|势能|牛顿|\d\s*(?:kg|m/s|kPa)\b", text,re.I) and re.search(r"\d|求|算",text):
        return Plan("物理","核算")
    if re.search(r"弹性|增长率|收益率|折现",text) and re.search(r"\d",text):
        return Plan("经济计算","核算")
    if re.search(r"概率|不放回|有放回|条件概率|抽样",text):
        return Plan("概率","核算")
    if re.search(r"计算(?!机)|解题|求解|求证|证明|推导|求[值和积导极]|方程|矩阵|概率|微分|积分|极限|导数|通路|有向边|几何|函数|解答|验算|乘积|行列式|多少|为什么是\s*\d|\d\s*[×÷+*/=^−-]|[=∑∫√]", text):
        return Plan("数理", "核算")
    if packet["image"] and re.search(r"步骤|过程|求解|答案|解法|列式",q):
        return Plan("数理","核算")
    if packet["quotes"] or packet["image"]:
        return Plan("资料解读", "千问", (("DeepSeek","找出问题所依赖的条件与片段编号，指出资料缺口，不猜测"),))
    if re.search(r"总结|摘要|归纳|整理|提纲|概括|思维导图", q):
        return Plan("归纳", "千问", (("豆包","确定读者、格式、篇幅和要突出的重点，不补充事实"),))
    if re.search(r"对比|比较|分析|设计|方案|计划|优缺点|论证|规划", q):
        return Plan("分析", "千问", (("DeepSeek","列出核心约束、因果关系及反例"),
                                    ("豆包","提取读者目标，给出一个贴近学生的具体例子和表达建议")))
    if re.search(r"通俗|举例|生活例子|打比方|没懂|大白话", q):
        return Plan("通俗讲解","豆包",(("千问","列出定义、适用范围和类比的边界"),))
    if re.fullmatch(r"(?:你好|您好|谢谢|嗨|在吗|早上好|再见|hi|hello|好的|谢谢你)[呀啊吗哦！!？?。~\s]*", q, re.I):
        return Plan("日常交流","豆包")
    return Plan("知识问答","千问")


def plan(packet):
    route = _plan(packet)
    # For short, self-contained replies the coordination cost exceeds the writing task.
    q = packet["question"]
    if (not packet["quotes"] and not packet["image"] and not refers_back(packet)
            and route.lead != "核算" and len(q) <= 150
            and not re.search("核验|验证|复核|多模型|详细|分步|严谨|测试|检查|纠错", q)
            and re.search(r"一句话|简短|简答|简要|简洁|直接回答|限(?:[1-9][0-9]?|100)字|(?<!\d)(?:\d{1,2}|100)\s*字(?:内|以内)", q)):
        return Plan(route.intent, "DeepSeek" if route.intent == "分析" else route.lead)
    return route
