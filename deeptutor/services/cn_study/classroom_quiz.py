"""Create a native OpenMAIC quiz from the authorized reader's recall cues."""
from random import Random


def build(stage_id, name, source, created):
    points = [p for p in source["points"] if "____" in p["prompt"] and p["term"].strip()]
    terms = list(dict.fromkeys(p["term"] for p in points))
    rng = Random(stage_id)
    questions = []
    for point in points:
        term = point["term"]
        others = [t for t in terms if t != term and t not in point["quote"]]
        if not others:
            continue
        choices = [term, *rng.sample(others, min(len(others), 3))]
        rng.shuffle(choices)
        options = [dict(value=k, label=t) for k, t in zip("ABCD", choices)]
        questions.append(dict(
            id=f"recall-{len(questions)}", type="single", points=1,
            question="根据教材原文填空：" + point["prompt"],
            options=options, answer=[options[choices.index(term)]["value"]],
            analysis=point["quote"], hasAnswer=True))
        if len(questions) == 5:
            break
    if not questions:
        raise ValueError("Not enough distinct cues")
    times = dict(createdAt=created*1000, updatedAt=created*1000)
    return dict(dslVersion="0.3.0", stage=dict(id=stage_id, name=name, **times),
                scenes=[dict(id="recall", stageId=stage_id, type="quiz", order=1,
                             title=f"教材第 {source['page']} 页 · 原文回忆",
                             content=dict(type="quiz", questions=questions))],
                outline=dict(outlines=[], generationComplete=True, **times))
