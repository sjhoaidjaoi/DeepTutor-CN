"""Small, exact worked examples. Require both a statement of the rule and usable inputs."""
from fractions import Fraction
import re
from unicodedata import normalize

NUM = r"[0-9]{1,8}(?:\.[0-9]{1,6})?"
EQ = re.compile(rf"(?<![^，,、;:。？！?!\u4e00-\u9fff])([+-]?(?:{NUM})?)x([+-](?:{NUM})?)y=([+-]?{NUM})(?=$|[,、;。?!])", re.ASCII)
RULES = {
    "欧姆定律": r"欧姆定律.*(?:U=I[×*·]?R|I=U/R|电流(?:等于|是)电压(?:与电阻的比值|除以电阻))",
    "条件概率": r"条件概率.*P\(A\|B\)=P\(A∩B\)/P\(B\)",
    "二元一次方程组": r"(?:方程组.*消元|消元.*方程组)",
}


def compact(text):
    return re.sub(r"[\s$]+", "", normalize("NFKC", text)).replace("−", "-").replace("Ω", "Ω")


def topic(question):
    q = compact(question)
    if "=" not in q:
        return ""
    if "欧姆定律" in q or re.search(r"[UIR]=[0-9].{0,24}[VAΩ]", q):
        return "欧姆定律"
    if "条件概率" in q or "P(A|B)" in q:
        return "条件概率"
    if ("方程组" in q or "消元" in q) and "x" in q and "y" in q:
        return "二元一次方程组"
    return ""


def disputed(name, quote):
    text = compact(quote)
    if re.search(r"不适用|不成立|公式错误|不满足|不能用|不可以用|不正确", text):
        return True
    if name == "欧姆定律":
        return bool(re.search(r"U=(?:I/R|R/I|I[+-]R)|I=(?:R/U|U[×*·]?R)|R=(?:I/U|U[×*·]?I)", text))
    if name == "条件概率":
        return "P(A|B)=P(A∩B)/P(A)" in text
    return False


def supports(name, quote):
    text = compact(quote)
    return bool(re.search(RULES[name], text) and not disputed(name, text)
                and not re.search(r"错误|无需", text))


def _ohm(q):
    units = {"U": "V", "I": "A", "R": "Ω"}
    names = {"电压": "U", "电流": "I", "电阻": "R"}
    for label, symbol in names.items():
        q = q.replace(label, symbol)
    data = re.findall(rf"([UIR])=({NUM})([VAΩ])(?=$|[,、;。?!])", q)
    values = {k: Fraction(v) for k, v, _ in data}
    if (q.count("=") != 2 or len(values) != 2 or any(units[k] != u for k, _, u in data)
            or re.search("非欧姆|非线性|交流|并联|串联|温度改变", q)):
        raise ValueError("请给出同一欧姆导体的两个量，使用 V、A、Ω，例如 U=12V，R=4Ω。")
    target = next(k for k in units if k not in values)
    asked = re.findall(r"(?:求|计算|算出)(?:出)?([UIR])", q)
    if any(k != target for k in asked) or any(v <= 0 for v in values.values()):
        raise ValueError("请确认待求量，当前示例只处理两个已知量均为正的情况。")
    a, b = {"U": "IR", "I": "UR", "R": "UI"}[target]
    op = "×" if target == "U" else "÷"
    x, y = values[a], values[b]
    value = x * y if target == "U" else x / y
    values[target] = value
    if values["U"] != values["I"] * values["R"]:
        raise ValueError("回代电压不一致。")
    return f"{target} = {value} {units[target]}", [
        "先确认温度等条件不变，元件符合欧姆定律 U=IR。",
        f"整理为 {target}={a}{op}{b}，代入 {x}{op}{y}={value}。",
        f"回代 I×R={values['I']}×{values['R']}={values['U']} V，与电压一致。",
    ], ("电压不变，电阻增大到原来的两倍，电流如何变化？", "按 I=U/R，电流减半。")


def _probability(q):
    pairs = re.findall(rf"P\((A∩B|B∩A|B)\)=({NUM}%?)(?=$|[,;。?!、])", q)
    data = {k.replace("B∩A", "A∩B"): Fraction(v.rstrip("%")) / (100 if "%" in v else 1)
            for k, v in pairs}
    if q.count("=") != 2 or len(data) != 2 or "P(A|B)" not in q or "P(B|A)" in q:
        raise ValueError("请分别给出 P(A∩B) 与 P(B)，并明确求 P(A|B)，不能交换条件。")
    joint, base = data["A∩B"], data["B"]
    if not 0 < base <= 1 or not 0 <= joint <= base:
        raise ValueError("需满足 0 < P(B) ≤ 1 且 0 ≤ P(A∩B) ≤ P(B)，请检查输入。")
    value = joint / base
    if value * base != joint or not 0 <= value <= 1:
        raise ValueError("复算不通过。")
    return f"P(A|B) = {value}（约 {float(value):.6g}）", [
        "已知 B 发生，分母只计算 B 内的概率，分子只保留 A 与 B 的交集。",
        f"P(A|B) = P(A∩B) ÷ P(B) = {joint} ÷ {base} = {value}。",
        f"用乘法核对，{value} × {base} = {joint}。这里不需要独立性假设。",
    ], ("同一组数据能推出 P(B|A) 吗？", "还需要知道 P(A) 且它大于零，不能直接倒置条件。")


def _linear(q):
    matches = EQ.findall(q)
    if len(matches) != 2 or q.count("=") != 2:
        raise ValueError("请写出两个形如 2x+y=5，x-y=1 的一次方程，按 x、y 排列。")
    def row(items):
        return tuple(Fraction(v + "1" if v in ("", "-", "+") else v) for v in items)
    (a, b, c), (d, e, f) = map(row, matches)
    if not (a or b) or not (d or e):
        raise ValueError("有一行两个未知量的系数都为零，请先检查这行约束。")
    det = a * e - b * d
    dx, dy = c * e - b * f, a * f - c * d
    steps = [f"第一式乘 {e}，再减去第二式的 {b} 倍，消去 y 得 {det}x={dx}。",
             f"第二式乘 {a}，再减去第一式的 {d} 倍，消去 x 得 {det}y={dy}。"]
    if not det:
        inconsistent = dx != 0 or dy != 0
        steps.append("出现零等于非零常数，两式矛盾。" if inconsistent else "两行约束成比例，只有一个独立方程。")
        answer = "无解" if inconsistent else "无穷多解"
    else:
        x, y = dx / det, dy / det
        if (a*x+b*y, d*x+e*y) != (c, f):
            raise ValueError("代回两行不一致。")
        steps.append(f"两式分别除以 {det}，代回原方程的左端依次得到 {c} 和 {f}，与右端一致。")
        answer = f"x={x}，y={y}"
    return answer, steps, ("消元后未知数系数都为零时一定无解吗？", "要检查常数项。两行非零约束成比例且相容时有无穷多解。")


def solve(name, question):
    return {"欧姆定律": _ohm, "条件概率": _probability, "二元一次方程组": _linear}[name](compact(question))
