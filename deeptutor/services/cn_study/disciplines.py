"""Version-one university drills. Numeric parameters only, no expression evaluation."""
import re

TASKS = {
    "slope": ("calculus", 4, ()), "product": ("calculus", 5, ("slope",)),
    "chain": ("calculus", 6, ("slope",)),
    "dot": ("linear", 4, ()), "entry": ("linear", 4, ("dot",)), "det": ("linear", 5, ()),
    "force": ("physics", 4, ()), "momentum": ("physics", 5, ()), "energy": ("physics", 6, ("force",)),
}
PATTERNS = {
    "product": "乘积法则|乘积求导", "chain": "链式法则|复合函数",
    "slope": "导数|求导|切线斜率|微分", "det": "行列式",
    "entry": "矩阵乘|矩阵相乘", "dot": "点积|内积|数量积",
    "momentum": "动量", "energy": "动能", "force": "合力|加速度|牛顿第二定律",
}
DATA = {
    "slope": [(2,3), (3,3), (2,-2)],
    "product": [(2,3), (4,5), (3,-4)],
    "chain": [(2,1,2), (3,1,2), (2,1,-2)],
    "dot": [(1,2,3,4), (3,2,5,1), (-3,2,3,2)],
    "entry": [(2,1,3,4), (3,1,4,-1), (-1,3,2,3)],
    "det": [(1,2,3,4), (4,2,1,3), (-3,1,2,-5)],
    "force": [(2,3),(4,5),(3,-4)],
    "momentum": [(3,4),(7,3),(5,-2)],
    "energy": [(2,3),(4,4),(6,-5)],
}


def match(text):
    return next((k for k,p in PATTERNS.items() if re.search(p,text)),None)


def item(condition, index):
    values = DATA[condition][index]
    a,b = values[:2]
    if condition == "slope":
        prompt = f"f(x)={a}x²，在 x={b} 处的切线斜率是多少？"
    elif condition == "product":
        prompt = f"对 f(x)=x(x+{a}) 使用乘积法则，求 f′({b})。"
    elif condition == "chain":
        prompt = f"求复合函数 f(x)=({a}x+{b})² 在 x={values[2]} 处的导数。"
    elif condition in {"dot","entry","det"}:
        c,d = values[2:]
        if condition == "dot":
            prompt = f"求向量 ({a},{b}) 和 ({c},{d}) 的点积。"
        elif condition == "entry":
            prompt = f"A 第一行为 ({a},{b})，B 第二列为 ({c},{d})ᵀ。求 AB 第 1 行第 2 列的元素。"
        else:
            prompt = f"矩阵的两行分别为 ({a},{b}) 和 ({c},{d})，求它的行列式。"
    else:
        amount, target = {
            "force": ("加速度为 "+str(b)+" m/s²","合力的 x 分量（N）"),
            "momentum": ("速度为 "+str(b)+" m/s","动量的 x 分量（kg·m/s）"),
            "energy": ("速度为 "+str(b)+" m/s","动能（J）"),
        }[condition]
        prompt = f"质量 {a} kg 的质点沿 x 轴运动，{amount}。求{target}。"
    return {"rule":"numeric", "skill":condition, "values":list(values), "prompt":prompt}


def solve(item):
    skill = item["skill"]
    a,b,*rest = item["values"]
    if skill == "slope":
        rule, expr, value = "幂函数求导，f′(x)=2ax", f"2×{a}×({b})", 2*a*b
    elif skill == "product":
        rule, expr, value = "两项分别求导，f′(x)=(x+a)+x", f"2×({b})+{a}", 2*b+a
    elif skill == "chain":
        x, = rest
        rule, expr, value = "先求外层导数，再乘内层导数", f"2×({a}×({x})+{b})×{a}", 2*(a*x+b)*a
    elif skill in {"dot","entry"}:
        c,d = rest
        rule = "对应分量乘积求和" if skill=="dot" else "第一行与第二列做点积"
        expr, value = f"({a})×({c})+({b})×({d})", a*c+b*d
    elif skill == "det":
        c,d = rest
        rule, expr, value = "主对角积减去副对角积", f"({a})×({d})−({b})×({c})", a*d-b*c
    elif skill in {"force","momentum"}:
        rule = "牛顿第二定律 Fₓ=maₓ" if skill=="force" else "动量 pₓ=mvₓ"
        expr, value = f"{a}×({b})", a*b
    elif skill == "energy":
        rule, expr, value = "动能 E=mv²/2，注意速度要平方", f"{a}×({b})²÷2", a*b*b//2
    else:
        raise ValueError("Unknown subject")
    return str(value), [rule, f"{expr} = {value}"]
