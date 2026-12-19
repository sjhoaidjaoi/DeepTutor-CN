"""Independent checks for unambiguous small numeric exercises. Never execute text."""
from copy import deepcopy
import re
from unicodedata import normalize

NUMBER = r"(-?[0-9]{1,5})"


def _value(x):
    if x%2 == 0:
        return x//2
    return x/2


def compute(question, sources):
    raw=normalize("NFKC", question.replace("²","^2")).replace("−","-").lower()
    q=re.sub(r"\s+","",raw)
    for ref,source in enumerate(sources,1):
        quote=source["quote"]
        if "链式法则" in quote and "导数" in q:
            match=re.search(r"=\("+NUMBER+r"x([+-][0-9]{1,5})\)\^2(?:在|,在?)x="+NUMBER+r"(?=时|处|[,?。])", q)
            if match:
                a,b,x=map(int,match.groups())
                result=2*(a*x+b)*a
                text=f"外层平方求导后乘内层导数，2 × ({a} × ({x}) {b:+}) × ({a}) = {result}。"
                derivation=[f"设 u={a}x{b:+}，代入 x={x}，得到 u={a*x+b}。",
                            f"外层为 u²，导数为 2u，此处等于 {2*(a*x+b)}。内层导数为 {a}。",
                            f"应用链式法则，{2*(a*x+b)} × ({a}) = {result}。"]
                return dict(skill="chain",ref=ref,value=result,text=text,derivation=derivation,
                            intermediate={"内层导数":a,"外层导数":2*(a*x+b),"内层值":a*x+b,"外层值":(a*x+b)**2})
        if "点积" in quote and ("矩阵" in q or "乘积" in q):
            pair=r"\("+NUMBER+","+NUMBER+r"\)"
            match=re.search(r"第[一二三四五六七八九0-9]+行(?:是|为)?"+pair+
                            r"[,，]?第[一二三四五六七八九0-9]+列(?:是|为)?"+pair,q)
            if match:
                a,b,c,d=map(int,match.groups())
                result=a*c+b*d
                text=f"按行列对应相乘再求和，({a}) × ({c}) + ({b}) × ({d}) = {result}。"
                return dict(skill="entry",ref=ref,value=result,text=text)
        if "动能" in quote and "平方" in quote and "动能" in q:
            units=q.translate(str.maketrans("零一二三四五六七八九负","0123456789-"))
            match=re.search(r"质量(?:是|为)?([0-9]{1,4})(?:千克|kg),?速度(?:是|为)?"+NUMBER+r"(?:米每秒|m/s)",units)
            if match:
                mass,velocity=map(int,match.groups())
                if mass>0:
                    result=_value(mass*velocity**2)
                    text=f"动能 = {mass} × ({velocity})² ÷ 2 = {result} 焦耳。速度为零时动能也为零。"
                    return dict(skill="energy",ref=ref,value=result,text=text)
    return None


def reconcile(draft, check):
    """Fail closed on conflicting explicit answers, and retain the zero boundary."""
    if not check:
        return draft
    result=deepcopy(draft)
    for raw in re.findall(r"(?:等于|为|是)\s*([-−]?\d+(?:\.\d+)?)\s*(?:焦耳|J)?(?=[。；!！]|$)",
                          result["lesson"]):
        if float(raw.replace("−","-"))!=check["value"]:
            raise ValueError("Numeric disagreement")
    if check["skill"]=="energy":
        def fix(s):
            return re.sub(r"平方(后)?(?:恒为正|必为正|总是正|一定为正)(?:数)?",
                          "平方非负（速度为零时等于零）",s)
        result["lesson"]=fix(result["lesson"])
        result["pitfall"]=fix(result["pitfall"])
        for step in result["steps"]:
            step["text"]=fix(step["text"])
    return result
