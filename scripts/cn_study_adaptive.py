"""06-K isolated local Web launcher. The trial accepts only the six approved examples."""
import sys

from scripts import cn_study_studio as studio

PORTS = 18941,18942
CAPS = "qwen3.7-plus ≤ 8 次    text-embedding-v4 ≤ 6 次    合计 ≤ 0.14 元"


class KBudget(studio.pilot.Budget):
    def policy(self):
        return {"llm":(8,16000),"embedding":(6,1250)},140000


class AdaptiveClient(studio.DeskClient):
    source = "cn06k"
    adaptive = True
    text_limit = 8
    trial_root = studio.tutor.PROJECT / "artifacts/web-06k/trial"
    browser_origin = f"http://{studio.web.HOST}:{PORTS[1]}"
    budget_class = KBudget

    async def ask(self,role,instruction,material):
        if self.trial:
            from deeptutor.services.cn_study import formula_check,personal
            q=material.get("问题")
            texts=material.get("资料",[])
            if not self.allows(q,texts):
                raise studio.pilot.Stop("仅限指定材料")
            idx=studio.QUERIES.index(q)
            if idx in (1,3,4,5):
                if role!="核验员":
                    raise studio.pilot.Stop("确定性题只允许发送核验请求")
                check=formula_check.compute(studio.QUESTIONS[idx],[dict(quote=s) for s in texts])
                if not check or material.get("讲解")!=personal.proof(check):
                    raise studio.pilot.Stop("推导与授权题目不一致")
                self.pending[q]=personal.proof(check)
            if role=="核验员" and set(material.get("讲解",{}))!={"lesson","steps","pitfall"}:
                raise studio.pilot.Stop("推导含额外字段")
        return await super().ask(role,instruction,material)


if __name__=="__main__":
    try:
        studio.main(batch="06-K",ports=PORTS,client_type=AdaptiveClient,caps=CAPS)
    except KeyboardInterrupt:
        pass
    except studio.pilot.Stop as exc:
        print(str(exc))
        sys.exit(2)
    except Exception as exc:
        print("本机验证中断",type(exc).__name__)
        sys.exit(3)
