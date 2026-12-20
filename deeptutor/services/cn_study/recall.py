"""In-class recall attached to the original, owner-scoped study receipt.

Never store a student response, question, reference text or solution here.
The source page and its current digest are revalidated on every interaction.
"""
from hashlib import sha256
import json
import re
from time import time_ns
from unicodedata import normalize

from . import course_files, lesson_agents, training
from .store import RevisionConflict


def _key(source):
    return sha256(source["quote"].encode("utf8")).hexdigest()


def _question(source):
    text = source["quote"]
    if source.get("formula") or len(text) < 12 or text.endswith(("?", "？")):
        return None
    try:
        term = lesson_agents.cloze(text)
    except ValueError:
        return None
    prompt = text.replace(term, "____")
    if not 2 <= len(term) <= 20 or len(prompt.replace("____", "")) < 7:
        return None
    return prompt, term


def attach(payload, courses, data):
    """Attach at most one source-backed recall per scheduled course."""
    index = {c["id"]: c for c in courses}
    cards = {}
    for slot in data["plan"]:
        cid = slot["course_id"]
        # A focused plan must not send an unrelated passage to the planner via recall.
        evidence = slot.get("evidence")
        if not evidence and any("units" in branch for branch in data.get("branches", ())):
            # A partial keyword match may help find missing material. It is not a verified answer.
            continue
        if evidence:
            sources = [data["sources"][i - 1] for i in evidence
                       if data["sources"][i - 1]["course_id"] == cid]
        else:
            sources = [s for s in data["sources"] if s["course_id"] == cid]
        for source in sources:
            # A textbook hit can be an expanded, multi-sentence citation.
            row = next((r for r in index[cid].get("rows", ())
                        if r["ref"] == source["ref"] and r["quote"] in source["quote"]
                        and _question(r)), None)
            if row:
                cards[cid] = dict(ref=row["ref"], fingerprint=_key(row),
                                  state="ready", revision=0, at=0)
                break
    payload["recall"] = cards
    data["cards"] = brief(payload)


def brief(payload):
    return [dict(course_id=cid, state=item["state"], revision=item["revision"],
                 minutes=payload["actions"][cid]["minutes"])
            for cid, item in payload.get("recall", {}).items()]


def _clean(answer):
    # Compare against the missing text, not meaning or independent mastery.
    return re.sub(r"\s+", " ", normalize("NFKC", answer).strip())


def command(store, cid, receipt, action, revision, answer=""):
    from . import team, team_memory
    if (action not in ("open", "submit", "reveal") or not isinstance(answer, str)
            or len(answer)>120 or (action == "submit") != bool(_clean(answer))):
        raise ValueError
    with store.write() as db:
        owner = store.owner
        team._guard_independent(db, owner)
        record = db.execute("SELECT at,payload FROM team_runs WHERE owner=? AND id=?",
                            (owner, receipt)).fetchone()
        if not record:
            raise LookupError
        payload = json.loads(record[1])
        card = payload.get("recall", {}).get(cid)
        if card is None or cid not in payload["revisions"]:
            raise LookupError
        now = time_ns()//1_000_000
        if (not 0 <= now-record[0] <= 90*training.DAY or revision != card["revision"]
                or not team_memory._valid(db,owner,payload)):
            raise RevisionConflict
        for selected in payload["revisions"]:
            team._guard(db, owner, selected)
        source = next((r for r in course_files.passages(db, (owner,cid), card["ref"])
                       if _key(r) == card["fingerprint"]), None)
        question = _question(source) if source else None
        if not question:
            raise RevisionConflict
        prompt, term = question
        done = card["state"] in ("matched", "corrected")
        if action != "open":
            if done:
                raise RevisionConflict
            matched = action == "submit" and _clean(answer) == _clean(term)
            state = ("corrected" if card["revision"] else "matched") if matched else "review"
            card.update(state=state, revision=revision+1, at=now)
            db.execute("UPDATE team_runs SET payload=? WHERE owner=? AND id=?",
                       (json.dumps(payload), owner, receipt))
        goals = lesson_agents.exposures(dict(source=source))
        # Reopening the prompt is also exposure. Do not write a drill or score.
        db.executemany("INSERT INTO team_exposures VALUES(?,?,?) ON CONFLICT(owner,goal) "
                       "DO UPDATE SET exposed_at=max(exposed_at,excluded.exposed_at)",
                       [(owner, goal, now) for goal in goals])
        schedule = payload["actions"][cid]
        result = dict(prompt=prompt, state=card["state"], revision=card["revision"],
                      minutes=schedule["minutes"], page=source["page"], ref=card["ref"],
                      filename=source["filename"], goal=schedule["goal"], focus=schedule["focus"],
                      retest_after=now+training.DAY if goals else None)
        if action != "open" or done:
            result.update(answer=term, quote=source["quote"])
        return result
