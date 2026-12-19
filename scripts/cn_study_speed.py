"""06-M independent, question-only speed check. Never reopens the original trial."""
import sys

from scripts.cn_study_stream import PORTS,StreamClient,studio


class SpeedBudget(studio.pilot.Budget):
    def policy(self):
        return {"llm":(6,16000),"embedding":(2,1250)},100000


class SpeedClient(StreamClient):
    trial_root=studio.tutor.PROJECT/"artifacts/web-06m/speed"
    window_title="06-M 问答补测"
    source="cn06m_speed"
    text_limit=6
    embedding_limit=2
    assessment=False
    budget_class=SpeedBudget

    async def assess(self,data):
        raise studio.pilot.Stop("补测不允许批改")

    async def embed(self,strings):
        if not strings or strings[0] not in (studio.QUERIES[0],studio.QUERIES[2]):
            raise studio.pilot.Stop("补测仅对两个非数值问题使用向量")
        return await super().embed(strings)


if __name__=="__main__":
    if sys.argv[1:]!=["--trial"] or not (StreamClient.trial_root/"STOP").is_file():
        raise SystemExit("仅允许原试验封账后的单次六题补测")
    try:
        studio.main(batch="06-M",ports=PORTS,client_type=SpeedClient,
                    caps="仅六题问答，无批改 · 文本 ≤ 6 次，向量 ≤ 2 次，合计 ≤ 0.10 元")
    except studio.pilot.Stop as exc:
        print(str(exc))
        sys.exit(2)
    except Exception as exc:
        print("补测中断",type(exc).__name__)
        sys.exit(3)
