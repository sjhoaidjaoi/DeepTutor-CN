"""Reproducible C2 CPU experiment on synthetic data. Run as a module from the project root."""
import platform
from math import ceil
from random import Random
from statistics import median
from time import perf_counter_ns

from deeptutor.services.cn_study.planner import Candidate, solve

SEED = 20261218


def measure(fn):
    start = perf_counter_ns()
    result = fn()
    return result, (perf_counter_ns() - start) / 1e6


def timings():
    print(platform.platform(), platform.processor(), platform.python_version(), "seed", SEED)
    print("n retained exact first_ms p50_ms p95_ms")
    for n in (5, 10, 15, 16, 100):
        random = Random(SEED)
        pool = {str(i): Candidate(str(i % 8), str(i), random.randint(1, 5), random.randint(1, 3),
                                  (str(i-1),) if i and i % 5 == 0 else ())
                for i in range(n)}
        def once():
            return solve(pool, 30)

        reference, first = measure(once)
        samples = []
        for i in range(35):
            result, elapsed = measure(once)
            if result != reference or result["estimated_min"] > 30 or any(
                p not in result["plan"][:j] for j, k in enumerate(result["plan"]) for p in pool[k].requires
            ):
                raise RuntimeError("Invalid plan")
            if i >= 5:
                samples.append(elapsed)
        p95 = sorted(samples)[ceil(.95 * len(samples)) - 1]
        print(n, reference["retained"], reference["is_exact"], f"{first:.3f}",
              f"{median(samples):.3f}", f"{p95:.3f}")


def ablation():
    # 03A with E excluded. A, C and D are due in this synthetic snapshot.
    pool = {"A": Candidate("X", "bounds", 4, 3, focus=True, due=True),
            "B": Candidate("X", "dup", 6, 2, ("A",), focus=True),
            "C": Candidate("Y", "stack", 5, 1, due=True),
            "D": Candidate("Z", "stop", 8, 3, due=True)}
    neutral = {k: Candidate(v.goal, v.condition, v.minutes, 1, v.requires, v.focus, v.due)
               for k, v in pool.items()}

    def take(order, budget):
        picked = []
        for k in order:
            if budget >= pool[k].minutes and set(pool[k].requires).issubset(picked):
                picked.append(k)
                budget -= pool[k].minutes
        return picked

    print("budget method order minutes goals feasible elapsed_ms")
    for budget in (3, 12, 15):
        for name, fn in [
            ("due_proxy", lambda: take(sorted(pool, key=lambda k: not pool[k].due), budget)),
            ("greedy", lambda: take(sorted(pool, key=lambda k: -pool[k].gain / pool[k].minutes), budget)),
            ("C2", lambda: solve(pool, budget)["plan"]),
            ("no_C1", lambda: solve(neutral, budget)["plan"]),
        ]:
            keys, elapsed = measure(fn)
            cost = sum(pool[k].minutes for k in keys)
            valid = cost <= budget and all(set(pool[k].requires).issubset(keys[:j]) for j, k in enumerate(keys))
            print(budget, name, "".join(keys) or "-", cost, len({pool[k].goal for k in keys}), valid,
                  f"{elapsed:.4f}")


if __name__ == "__main__":
    timings()
    ablation()

