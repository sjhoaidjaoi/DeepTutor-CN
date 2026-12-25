"""Deterministic, bounded calculations. No execution of model-provided code."""
import ast
from fractions import Fraction
import math
import re


def exact(text, steps=None):
    if not isinstance(text, str) or len(text) > 220:
        raise ValueError
    text = text.strip().translate(str.maketrans({"×":"*", "÷":"/", "−":"-", "（":"(", "）":")"})).replace("^","**")
    if not re.fullmatch(r"[0-9 .+*/()\-]+", text) or "//" in text:
        raise ValueError
    try:
        root = ast.parse(text, mode="eval")
    except (SyntaxError, RecursionError) as exc:
        raise ValueError from exc
    if sum(1 for _ in ast.walk(root)) > 100:
        raise ValueError

    def visit(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return Fraction(ast.get_source_segment(text, node))
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = visit(node.operand)
            return value if isinstance(node.op, ast.UAdd) else -value
        if not isinstance(node, ast.BinOp):
            raise ValueError
        a, b = visit(node.left), visit(node.right)
        if isinstance(node.op, ast.Add):
            result = a + b
        elif isinstance(node.op, ast.Sub):
            result = a - b
        elif isinstance(node.op, ast.Mult):
            result = a * b
        elif isinstance(node.op, ast.Div) and b:
            result = a / b
        elif isinstance(node.op, ast.Pow) and b.denominator == 1 and abs(b) <= 32 and (a or b > 0):
            result = a ** int(b)
        else:
            raise ValueError
        if max(result.numerator.bit_length(), result.denominator.bit_length()) > 1200:
            raise ValueError
        if steps is not None:
            op = {ast.Add:"+", ast.Sub:"−", ast.Mult:"×", ast.Div:"÷", ast.Pow:"^"}[type(node.op)]
            line = f"({a}) {op} ({b})"
            if op in ("+", "−") and a.denominator != b.denominator:
                d = math.lcm(a.denominator, b.denominator)
                line += f" = {int(a*d)}/{d} {op} {int(b*d)}/{d}"
            steps.append(f"{len(steps)+1}. {line} = {result}")
        return result

    return visit(root.body)


def mul(a, b):
    if len(a[0]) != len(b):
        raise ValueError
    return [[sum(x*y for x,y in zip(row,col,strict=True)) for col in zip(*b)] for row in a]


def identity(n):
    return [[int(i == j) for j in range(n)] for i in range(n)]


def array(data):
    if (not isinstance(data,list) or not 1 <= len(data) <= 10
            or any(not isinstance(row,list) or not 1 <= len(row) <= 10
                   or len(row) != len(data[0]) for row in data)):
        raise ValueError
    if any(not re.fullmatch(r"-?\d{1,9}(?:/\d{1,9}|\.\d{1,8})?", str(x))
           for row in data for x in row):
        raise ValueError
    return [[Fraction(str(x)) for x in row] for row in data]


def matrix_calc(spec):
    op, *args = spec
    a = array(args[0])
    if op == "mul" and len(args) == 2:
        return mul(a, array(args[1]))
    n = len(a)
    if len(a[0]) != n:
        raise ValueError
    if op == "pow" and len(args) == 2 and type(args[1]) is int and 0 <= args[1] <= 16:
        result = identity(n)
        for _ in range(args[1]):
            result = mul(result,a)
        return result
    if op not in ("det","solve") or len(args) != (1 if op == "det" else 2):
        raise ValueError
    if op == "solve":
        rhs = array(args[1])
        if len(rhs) != n:
            raise ValueError
        a = [r+s for r,s in zip(a,rhs)]
    det = Fraction(1)
    for i in range(n):
        pivot = next((k for k in range(i,n) if a[k][i]), None)
        if pivot is None:
            if op == "det":
                return 0
            raise ValueError
        if pivot != i:
            a[i],a[pivot] = a[pivot],a[i]
            det *= -1
        det *= a[i][i]
        a[i] = [x/a[i][i] for x in a[i]]
        for k in range(n):
            if k != i:
                a[k] = [x-a[k][i]*y for x,y in zip(a[k],a[i])]
    return det if op == "det" else [row[n:] for row in a]


def calculation(spec):
    try:
        if isinstance(spec, str):
            return str(exact(spec))
        if isinstance(spec,list) and len(spec) in (2,3):
            if spec[0] in ("C","P") and len(spec) == 3 and all(type(n) is int and 0 <= n <= 100 for n in spec[1:]):
                return str((math.comb if spec[0]=="C" else math.perm)(*spec[1:]))
            value = matrix_calc(spec)
            if isinstance(value,list):
                return "[" + ", ".join("["+", ".join(map(str,r))+"]" for r in value)+"]"
            return str(value)
    except (ValueError, ArithmeticError, TypeError, IndexError):
        pass
    return None


def graph_data(graph):
    rows, edges, asks = graph["rows"], graph["edges"], graph["asks"]
    if not all(isinstance(x,list) and x for x in (rows,edges,asks)):
        raise ValueError
    labels = [v for row in rows for v in row]
    n = len(labels)
    if (not 2 <= n <= 12 or len(asks)>12 or len(edges)>n*n or
            any(type(x) is not int for x in labels) or sorted(labels) != list(range(1,n+1))):
        raise ValueError
    if any(not isinstance(e,list) or len(e)!=2 or any(type(x) is not int or x not in labels for x in e) for e in edges):
        raise ValueError
    if len({tuple(e) for e in edges}) != len(edges):
        raise ValueError
    for q in asks:
        if not isinstance(q,list) or not q:
            raise ValueError
        if q == ["reach"]:
            continue
        if q[0]=="pair" and len(q)==4 and all(type(v) is int and v in labels for v in q[1:3]):
            lengths = q[3]
        elif q[0] in ("all","closed","trace") and len(q)==2:
            lengths = [q[1]]
        else:
            raise ValueError
        if not isinstance(lengths,list) or not 1 <= len(lengths) <= 16 or any(type(k)!=int or not 1<=k<=16 for k in lengths):
            raise ValueError
    return n, sorted(edges), asks


def graph_focus(question):
    # A list such as “第1、2问” must not be reduced to just one item.
    matches = re.findall(r"第\s*([一二三四五六七八九十]|\d{1,2})\s*(?:小)?[问题]", question)
    if len(matches) == 1 and not re.search(r"[、和及与]\s*第?[一二三四五六七八九十\d]", question):
        part = matches[0]
        return int(part) if part.isdecimal() else "一二三四五六七八九十".index(part) + 1


def graph_steps(q, powers, traces):
    a = powers[1]
    n = len(a)
    if q[0] == "pair":
        _, u, v, lengths = q
        incoming = [j for j in range(n) if a[j][v-1]]
        if not incoming:
            return f"没有箭头指向 v{v}，因此任何正长度的通路都不能在这里结束。"
        lines = [f"先看最后一步。到 v{v} 之前只能在 " +
                 "、".join(f"v{j+1}" for j in incoming) + "。把到这些前驱的通路数相加即可。"]
        for k in lengths:
            count = powers[k][u-1][v-1]
            if k == 1:
                lines.append(f"- 长度 1，直接看 v{u} 到 v{v} " + ("有箭头，计 1 条。" if count else "没有箭头，计 0 条。"))
                continue
            terms = [powers[k-1][u-1][j] for j in incoming]
            line = f"- 长度 {k}，先走 {k-1} 步，再补最后一条边，" + " + ".join(map(str, terms)) + f" = {count} 条。"
            if k == 2 and count:
                line += "实际走法为 " + "、".join(f"v{u}→v{j+1}→v{v}" for j in incoming if a[u-1][j]) + "。"
            lines.append(line)
        return "\n".join(lines)
    if q[0] == "all":
        k = q[1]
        sums = [sum(row) for row in powers[k]]
        return (f"每条通路只有一个起点。先固定起点，把 $A^{{{k}}}$ 对应行的元素相加。"
                f"例如从 v1 出发有 " + " + ".join(map(str, powers[k][0])) + f" = {sums[0]} 条。"
                f"再按 v1 到 v{n} 的顺序加上各行小计，对角线上的回路也算在内。\n\n"
                + " + ".join(map(str, sums)) + f" = {sum(sums)}。")
    if q[0] in ("closed", "trace"):
        ks = range(1,q[1]+1) if q[0]=="closed" else [q[1]]
        lines = ["回路的起点和终点相同，所以只看主对角线。每个数代表从对应顶点出发又回到它的走法数。"]
        for k in ks:
            diagonal = [powers[k][j][j] for j in range(n)]
            lines.append(f"- 长度 {k}，" + " + ".join(map(str, diagonal)) + f" = {traces[k]} 条。")
        return "\n".join(lines)
    first = [next((k for k in range(1,n+1) if powers[k][0][j]), None) for j in range(n)]
    return (f"只关心能否走到。两点间若可达，去掉绕行后至多走 {n} 步（含回到自身的情况）。"
            "把各次幂同一位置的数相加，正数改写成 1，零仍为 0。"
            f"例如从 v1 出发，到各点的最短正长度依次为 {join([x or '不可达' for x in first])}。")


def graph_answer(graph, question=""):
    n, edges, asks = graph_data(graph)
    last = max(max(q[3]) if q[0]=="pair" else n if q[0]=="reach" else q[1] for q in asks)
    a = [[0]*n for _ in range(n)]
    for u,v in edges:
        a[u-1][v-1] = 1
    powers = [identity(n)]
    counts = identity(n)
    traces = [0]
    for _ in range(last):
        powers.append(mul(powers[-1],a))
        following = [[0]*n for _ in range(n)]
        for u,v in edges:
            for start in range(n):
                following[start][v-1] += counts[start][u-1]
        if following != powers[-1]:
            raise ArithmeticError
        counts = following
        traces.append(sum(counts[i][i] for i in range(n)))
    reach = [[int(any(p[i][j] for p in powers[1:])) for j in range(n)] for i in range(n)]
    values, explanations = [], []
    focus = graph_focus(question)
    short = bool(re.search(r"只(?:要|需|给|说|写|看)(?:最终)?(?:答案|结果)|不要(?:过程|步骤)|不用解释", question))
    if focus and not 1 <= focus <= len(asks):
        focus = None
    for i,q in enumerate(asks,1):
        if q[0]=="pair":
            _,u,v,steps=q
            values.append([powers[k][u-1][v-1] for k in steps])
            desc = f"从 v{u} 到 v{v}，长度依次为 {join(steps)}，读取各次幂第 {u} 行第 {v} 列"
        elif q[0]=="all":
            values.append(sum(map(sum,powers[q[1]])))
            desc = f"长度为 {q[1]} 的全部通路（含回路），将 $A^{{{q[1]}}}$ 所有元素相加"
        elif q[0] in ("closed","trace"):
            k = q[1]
            ts = traces[1:k+1] if q[0]=="closed" else [traces[k]]
            values.append(sum(ts))
            desc = (f"长度 1 至 {k} 的回路，按起点计数，各阶迹之和为 " if q[0]=="closed"
                    else f"长度 {k} 的回路，矩阵的迹为 ") + " + ".join(map(str,ts))
        else:
            values.append(reach)
            desc = f"可达矩阵，检查长度 1 至 {n} 是否存在通路"
        val=values[-1]
        result = matrix(val) if q[0]=="reach" else "**"+(join(val) if isinstance(val,list) else str(val))+"**"
        if focus and focus != i:
            continue
        if short:
            explanations.append(f"**（{i}）** {result}")
        else:
            explanations.append(f"**（{i}）{desc}**\n\n" + graph_steps(q, powers, traces) + f"\n\n本问结果为 {result}")
    if short:
        return values, "\n\n".join(explanations)
    intro = "按图中箭头识别到 " + "、".join(f"v{u}→v{v}" for u,v in edges) + "。"
    intro += "\n\n按顶点编号升序，行表示起点，列表示终点。允许重复经过顶点和边。邻接矩阵为 " + matrix(a)
    rule = ("**为什么用矩阵乘方？**\n\n$A_{ij}=1$ 表示从第 $i$ 个顶点一步走到第 $j$ 个顶点。"
            "走 $k$ 步时，先走 $k-1$ 步到中间点，再沿一条边到终点。按最后一步的起点分类求和，"
            "恰好就是矩阵乘法，所以 $(A^k)_{ij}$ 表示这样的走法数。")
    selected = [asks[focus-1]] if focus else asks
    upto = max(max(q[3]) if q[0]=="pair" else n if q[0]=="reach" else q[1] for q in selected)
    work = ""
    if n <= 7 and upto >= 2:
        work = "**中间矩阵，供逐项核对**\n\n" + "\n\n".join(
            matrix(powers[k]).replace("$$", f"$$A^{{{k}}}=", 1).strip()
            for k in sorted({*range(2,min(4,upto)+1),upto}))
    return values, "\n\n".join(filter(None,[intro,rule,*explanations,work]))


def join(values):
    return "，".join(map(str,values))


def matrix(rows):
    return "\n\n$$\\begin{pmatrix}" + r" \\ ".join(" & ".join(map(str,row)) for row in rows) + r"\end{pmatrix}$$"
