"""Local checks for unambiguous graph data, using exact rational arithmetic."""
from fractions import Fraction as F
from math import isqrt
import re
import unicodedata


def clean(label):
    text = unicodedata.normalize("NFKC", label.replace("²", "^2").replace("³", "^3"))
    return re.sub(r"[\s_{}]", "", text.replace("−", "-").replace("×", "*"))


def labels_key(labels, text=""):
    keys = []
    source = re.search(r"电源电压(?:恒为|为|是|=)\s*(\d+(?:\.\d+)?)\s*V\b", text)
    switch = re.search(r"开关\s*S\s*已?(?:闭合|断开)", text)
    for item in labels:
        value = clean(item)
        if re.fullmatch(r"[A-Z]{2}=\d+(?:\.\d+)?(?:cm|mm|km|m)", value):
            value = "".join(sorted(value[:2])) + value[2:]
        # Only discard redundant labels explicitly established by the stem.
        if source and value in {source[1]+"V", "U="+source[1]+"V"}:
            continue
        if switch and value == "S":
            continue
        keys.append(value)
    return sorted(keys)


def motion(labels, text):
    if labels[:2] != ["t/s", "v/(m/s)"] or not 4 <= len(labels) <= 36:
        return None
    points = []
    for label in labels[2:]:
        point = re.fullmatch(r"\((-?\d{1,6}(?:\.\d{1,6})?),(-?\d{1,6}(?:\.\d{1,6})?)\)", label)
        if not point:
            return None
        t, v = map(F, point.groups())
        if points and points[-1][0] >= t:
            return None
        if points and points[-1][1]*v < 0:
            # Split at the exact zero even when it is not a labelled vertex.
            x, y = points[-1]
            points.append((x + y*(t-x)/(y-v), F(0)))
        points.append((t, v))
    interval = re.search(r"(\d{1,6})\s*s?\s*(?:到|至|~|～|—|-)\s*(\d{1,6})\s*s", text)
    if not interval or tuple(map(int, interval.groups())) != (points[0][0], points[-1][0]):
        return None
    lines = ["每段位移等于速度图的有向梯形面积，速度变号时先在零点切开。\n"]
    areas = []
    for (t, u), (end, v) in zip(points, points[1:]):
        part = (end-t)*(u+v)/2
        areas.append(part)
        lines.append(f"- {t} 至 {end} s　({u} + ({v})) × ({end-t}) ÷ 2 = {part} m")
    x, length = sum(areas), sum(map(abs, areas))
    duration = points[-1][0]-points[0][0]
    lines.append(f"\n**位移**为各段带符号相加，得到 {x} m。**路程**为各段绝对值之和，得到 {length} m。")
    lines.append(f"**平均速度**为位移除以总时间，{x} ÷ {duration} = {x/duration} m/s（约 {float(x/duration):.6g} m/s）。")
    return "\n".join(lines)


def area(labels):
    # Whole bounded region between a unit parabola and an affine function.
    funcs = [s for s in labels if s not in {"x轴", "y轴", "阴影区域", "阴影", "x", "y"}]
    if len(funcs) != 2 or "y=x^2" not in funcs:
        return None
    funcs.remove("y=x^2")
    line = re.fullmatch(r"y=([+-]?\d{0,4})x([+-]\d{1,4})?", funcs[0])
    if not line:
        return None
    m = int(line[1]+"1" if line[1] in ("", "+", "-") else line[1])
    b = int(line[2] or 0)
    disc = m*m+4*b
    if disc <= 0 or isqrt(disc)**2 != disc:
        return None
    lo, hi = F(m-isqrt(disc), 2), F(m+isqrt(disc), 2)

    def primitive(x):
        return m*x*x/2+b*x-x**3/3

    upper, lower = primitive(hi), primitive(lo)
    if upper-lower != (hi-lo)**3/6:
        return None
    return (f"联立 $y=x^2$ 与 ${funcs[0]}$，解 $x^2={funcs[0][2:]}$，得交点横坐标 {lo} 和 {hi}。\n\n"
            f"两交点之间直线在上，抛物线在下。上减下得到被积函数 ${funcs[0][2:]}-x^2$。\n\n"
            f"$$S=\\int_{{{lo}}}^{{{hi}}}({funcs[0][2:]}-x^2)\\,dx$$\n\n"
            f"取原函数 $F(x)=({m})x^2/2+({b})x-x^3/3$。代入得 $F({hi})={upper}$，$F({lo})={lower}$。\n\n"
            f"**阴影面积** $S=F({hi})-F({lo})={upper}-({lower})={upper-lower}$。")


def exact_diagram(topic, question):
    text, sep, raw = topic.partition("\n图示标注：")
    # Only handle unrestricted requests for a complete solution.
    request = re.sub(r"[\s，。！,!?？]", "", question)
    if not sep or not re.fullmatch(
        r"(?:麻烦|帮我|请)?(?:根据图示|根据图片|读出图片中的题目)?"
        r"(?:解题|解答|求解|解一下|计算|做一下|解出)?(?:这道题|本题)?"
        r"(?:(?:并)?(?:列出|给出|写出)?(?:详细的?|完整的?|关键)?"
        r"(?:答案和)?(?:解题)?(?:过程|步骤)(?:及结果)?)?", request
    ):
        return None
    labels = list(map(clean, raw.split("；")))
    stem = re.sub(r"[\s，。！？、,!?]", "", text)
    if re.fullmatch(
        r"(?:如图所示|如图)?(?:求|计算)(?:出)?(?:图中|如图所示的)?"
        r"(?:两条曲线|直线与抛物线|抛物线与直线)(?:在两个交点之间)?"
        r"(?:所)?围成的(?:阴影|图形|区域|阴影部分)?(?:的)?面积(?:列出积分上下限和被积函数)?", stem
    ):
        return area(labels)
    if re.fullmatch(
        r"(?:质点|物体|小车)?(?:沿直线运动|做直线运动)?(?:如图所示|图中|图像|图线)?"
        r"(?:各段均为直线|各段都是直线|为折线)(?:求|计算)"
        r"\d{1,6}s?(?:到|至|~|～|—|-)\d{1,6}s内的?位移路程(?:和|与|及)?平均速度", stem
    ):
        return motion(labels, stem)
    return None
