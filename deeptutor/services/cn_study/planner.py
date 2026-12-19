"""Bounded, deterministic selection over a trusted course snapshot."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Candidate:
    goal: str
    condition: str
    minutes: int
    gap: int
    requires: tuple[str, ...] = ()
    focus: bool = False
    due: bool = False
    order: int = 0

    @property
    def gain(self):
        return 3 * self.focus + 2 * self.gap + self.due


def _closures(pool):
    closures, errors = {}, {}

    def visit(k, path):
        if k in closures or k in errors:
            return
        if k in path:
            for member in path[path.index(k):]:
                errors[member] = "cycle"
            return
        group = {k}
        for p in pool[k].requires:
            if p in pool:
                visit(p, path + [k])
            if p not in closures:
                errors.setdefault(k, "dependency")
                return
            group.update(closures[p])
        if not _unique(pool, group):
            errors[k] = "duplicate"
        else:
            closures[k] = group

    for k in pool:
        visit(k, [])
    return closures, errors


def _unique(pool, keys):
    return len({(pool[k].goal, pool[k].condition) for k in keys}) == len(keys)


def _reduce(pool, closures, required, budget):
    """Shortlist whole closures, first diversifying goals, then by marginal gain."""
    kept = set(required)
    while len(kept) < 15:
        goals = {pool[k].goal for k in kept}
        choices = []
        for k, group in closures.items():
            extra = group - kept
            if not extra or len(extra) + len(kept) > 15:
                continue
            if sum(pool[j].minutes for j in group | required) > budget or not _unique(pool, group | required):
                continue
            ratio = sum(pool[j].gain for j in extra) / sum(pool[j].minutes for j in extra)
            choices.append((pool[k].goal in goals, -ratio, -pool[k].gain, k))
        if not choices:
            break
        kept.update(closures[min(choices)[-1]])
    return kept


def _best(pool, kept, required, budget):
    keys = sorted(kept)
    bits = {k: 1 << i for i, k in enumerate(keys)}
    need = sum(bits[k] for k in required)
    targets = sorted({pool[k].goal for k in keys})
    rows = []
    for k in keys:
        row = pool[k]
        dup = sum(bits[j] for j in keys if j != k and
                  (pool[j].goal, pool[j].condition) == (row.goal, row.condition))
        rows.append((sum(bits[p] for p in set(row.requires)), dup, row.minutes,
                     row.gain, 1 << targets.index(row.goal)))
    rank, winner = None, []
    for mask in range(1 << len(keys)):
        if mask & need != need:
            continue
        minutes = score = covered = 0
        remaining = mask
        while remaining:
            flag = remaining & -remaining
            deps, dup, cost, gain, target = rows[flag.bit_length() - 1]
            minutes += cost
            if minutes > budget or deps & mask != deps or dup & mask:
                break
            covered |= target
            score += gain
            remaining ^= flag
        else:
            candidate = (-score, -covered.bit_count(), minutes)
            if rank is None or candidate <= rank:
                ids = [k for k in keys if mask & bits[k]]
                if rank != candidate or ids < winner:
                    rank, winner = candidate, ids
    return winner


def solve(pool: dict[str, Candidate], budget: int, locked=frozenset()):
    if budget < 0 or any(row.minutes <= 0 for row in pool.values()):
        raise ValueError
    closures, omissions = _closures(pool)
    required = set().union(*(closures.get(k, set()) for k in locked))
    minimum = sum(pool[k].minutes for k in required)
    conflict = ""
    if not locked.issubset(closures) or not _unique(pool, required):
        conflict = "LOCK_CONFLICT"
        minimum = None
    elif len(required) > 15:
        conflict = "NEED_NARROW_SCOPE"
    elif minimum > budget:
        conflict = "LOCK_BUDGET"
    exact = len(closures) <= 15
    kept = set(closures) if exact else set()
    if not exact and not conflict:
        kept = _reduce(pool, closures, required, budget)
    chosen = [] if conflict else _best(pool, kept, required, budget)
    ordered = []
    pending = set(chosen)
    while pending:
        layer = [k for k in pending if not pending.intersection(pool[k].requires)]
        ordered.extend(sorted(layer, key=lambda k: (k not in locked, -pool[k].gain, pool[k].order, k)))
        pending.difference_update(layer)
    for k, group in closures.items():
        if k in chosen:
            continue
        if conflict:
            reason = "conflicting"
        elif sum(pool[j].minutes for j in group) > budget:
            reason = "tooLong"
        elif k not in kept:
            reason = "reduced"
        elif not _unique(pool, set(chosen) | group):
            reason = "duplicate"
        elif set(pool[k].requires) - set(chosen):
            reason = "dependency"
        else:
            reason = "deferred"
        omissions[k] = reason
    return dict(plan=ordered, score=sum(pool[k].gain for k in chosen),
                estimated_min=sum(pool[k].minutes for k in chosen),
                coverage=sorted({pool[k].goal for k in chosen}), feasible=not conflict,
                conflict=conflict, minimum=minimum, is_exact=exact,
                candidates=len(pool), retained=len(kept), omissions=omissions)

