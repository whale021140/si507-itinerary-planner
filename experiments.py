"""Measure the DS&A decision on real data and write docs/results.md.

    python experiments.py            # about one to two minutes

Three experiments, all on the Chicago attractions and the travel matrix the
app uses (openrouteservice if data/ has it, else straight line):

1. Quality: how often greedy returns a worse itinerary than the exact
   backtracking planner, and by how much, over random starts, interest
   weights and time budgets.
2. Scale: running time of backtracking and brute force as the number of
   candidates n grows.
3. Ablation: what the dominance prune buys, by running backtracking with and
   without it on the same inputs.
4. Opening hours: how often a plan made without hours would send the user to
   a closed place on a Saturday, and what respecting hours costs in value.
5. Candidate selection: nearest k vs best value per minute from the start.

Every random choice comes from a fixed seed, so the numbers are reproducible.
"""

from __future__ import annotations

import dataclasses
import random
import statistics
import sys
import time
from pathlib import Path

from itinerary.catalog import Catalog
from itinerary.interests import CATEGORIES, UNPLANNABLE
from itinerary.planner import Problem, SearchStats, backtracking, brute_force, evaluate, greedy

DATA = Path("data")
OUT = Path("docs/results.md")
BUDGETS = (240, 360, 480)


def random_problems(cat, matrix, n, count, seed):
    rng = random.Random(seed)
    starts = cat.plannable()
    cats = [c for c in CATEGORIES if c not in UNPLANNABLE]
    out = []
    while len(out) < count:
        weights = {c: rng.randint(0, 5) for c in cats}
        p = cat.problem(rng.choice(starts).key, weights, rng.choice(BUDGETS), matrix, k=n)
        if len(p.candidates) == n:  # keep only inputs of the size being measured
            out.append(p)
    return out


def timed(fn, *args, **kw):
    t = time.perf_counter()
    result = fn(*args, **kw)
    return result, time.perf_counter() - t


def quality(cat, matrix, n=12, count=300, seed=2026):
    rows = []
    for p in random_problems(cat, matrix, n, count, seed):
        g, b = greedy(p), backtracking(p)
        assert g.score <= b.score + 1e-9 and b.total_minutes <= p.budget + 1e-9
        rows.append((p.budget, g.score, b.score))
    lines = ["| Budget | Inputs | Greedy worse | Mean gap when worse | Largest gap |", "| --- | --- | --- | --- | --- |"]
    for budget in (*BUDGETS, None):
        sel = [r for r in rows if budget is None or r[0] == budget]
        worse = [1 - g / b for _, g, b in sel if b > g + 1e-9]
        label = "all" if budget is None else f"{budget // 60} h"
        mean = f"{100 * statistics.mean(worse):.1f}%" if worse else "n/a"
        big = f"{100 * max(worse):.1f}%" if worse else "n/a"
        lines.append(f"| {label} | {len(sel)} | {len(worse)} ({100 * len(worse) / len(sel):.0f}%) | {mean} | {big} |")
    return lines


def scale(cat, matrix, sizes=range(4, 19, 2), count=30, seed=7, brute_max=8):
    lines = ["| n | Backtracking median | Backtracking max | Median nodes | Brute force median | Orders brute force tries |",
             "| --- | --- | --- | --- | --- | --- |"]
    summary = {}
    bf_per_order = None  # seconds per order tried, measured at the largest n brute force runs
    for n in sizes:
        probs = random_problems(cat, matrix, n, count, seed + n)
        bt, nodes = [], []
        for p in probs:
            st = SearchStats()
            _, dt = timed(backtracking, p, st)
            bt.append(dt)
            nodes.append(st.nodes)
        orders = sum(_perm(n, r) for r in range(n + 1))
        if n <= brute_max:
            bf = [timed(brute_force, p)[1] for p in probs[:10]]
            bf_cell = f"{1000 * statistics.median(bf):.1f} ms"
            bf_per_order = statistics.median(bf) / orders
        else:
            bf_cell = f"not run; estimated {_duration(bf_per_order * orders)}"
        summary[n] = max(bt)
        lines.append(f"| {n} | {1000 * statistics.median(bt):.1f} ms | {1000 * max(bt):.1f} ms | "
                     f"{int(statistics.median(nodes))} | {bf_cell} | {orders:,} |")
    return lines, summary


def ablation(cat, matrix, n=10, count=30, seed=99):
    rows = []
    for p in random_problems(cat, matrix, n, count, seed):
        with_, t1 = timed(backtracking, p)
        without, t2 = timed(backtracking, p, None, False)
        assert with_.key() == without.key()
        rows.append((t1, t2))
    t_with = [r[0] for r in rows]
    t_without = [r[1] for r in rows]
    return [
        "| Variant | Median | Max |",
        "| --- | --- | --- |",
        f"| With dominance prune | {1000 * statistics.median(t_with):.1f} ms | {1000 * max(t_with):.0f} ms |",
        f"| Without (budget + bound only) | {1000 * statistics.median(t_without):.1f} ms | {1000 * max(t_without):.0f} ms |",
    ]


def _random_inputs(cat, matrix, count, seed):
    rng = random.Random(seed)
    starts = cat.plannable()
    cats = [c for c in CATEGORIES if c not in UNPLANNABLE]
    for _ in range(count):
        yield rng.choice(starts).key, {c: rng.randint(0, 5) for c in cats}, rng.choice(BUDGETS)


def hours_effect(cat, matrix, n=12, count=300, seed=31, weekday=5, start_minute=9 * 60):
    """Plan without hours, then check that plan against Saturday hours; compare with the hours-aware plan."""
    broken, hit_closed, losses, waits, used = 0, 0, [], [], 0
    for start, w, budget in _random_inputs(cat, matrix, count, seed):
        p_any = cat.problem(start, w, budget, matrix, k=n)
        if not p_any.candidates:
            continue
        used += 1
        b_any = backtracking(p_any)
        windowed = tuple(dataclasses.replace(c, windows=cat.windows(c.id, weekday, start_minute))
                         for c in p_any.candidates)
        if evaluate(Problem(start, windowed, matrix, budget), b_any.order) is None:
            broken += 1
            by_id = {c.id: c for c in windowed}
            hit_closed += any(by_id[i].windows == () for i in b_any.order)
        b_hours = backtracking(cat.problem(start, w, budget, matrix, k=n, weekday=weekday, start_minute=start_minute))
        if b_any.score > 0:
            losses.append(1 - b_hours.score / b_any.score)
        waits.append(sum(s.wait for s in b_hours.stops))
    known = sum(cat.hours(a.key) is not None for a in cat.plannable())
    with_text = sum(bool(a.hours) for a in cat.plannable())
    return [
        f"Hours read with confidence for {known} of {len(cat.plannable())} plannable places "
        f"({with_text} have any hours text); the rest are treated as open.",
        "",
        "| Measure | Value |",
        "| --- | --- |",
        f"| Inputs | {used} |",
        f"| Plan made without hours breaks on Saturday | {broken} ({100 * broken / used:.0f}%) |",
        f"| ... of which it visits a place closed all day | {hit_closed} |",
        f"| Mean value lost by respecting hours | {100 * statistics.mean(losses):.1f}% |",
        f"| Inputs that lose any value | {sum(x > 1e-9 for x in losses)} |",
        f"| Largest value lost | {100 * max(losses):.1f}% |",
        f"| Plans that wait for an opening | {sum(x > 0 for x in waits)} |",
    ]


def selection_effect(cat, matrix, n=12, count=300, seed=47):
    """Optimal value with the nearest k vs the k with best value per minute from the start."""
    gains, reach_near, reach_rate, used = [], [], [], 0
    for start, w, budget in _random_inputs(cat, matrix, count, seed):
        near = cat.problem(start, w, budget, matrix, k=n)
        rate = cat.problem(start, w, budget, matrix, k=n, selection="value_rate")
        if not near.candidates:
            continue
        used += 1
        bn, br = backtracking(near), backtracking(rate)
        if bn.score > 0:
            gains.append(br.score / bn.score - 1)
        reach_near.append(max(matrix.get(start, c.id) for c in near.candidates))
        reach_rate.append(max(matrix.get(start, c.id) for c in rate.candidates))
    better = sum(g > 1e-9 for g in gains)
    worse = sum(g < -1e-9 for g in gains)
    return [
        "| Measure | Nearest k | Best value per minute |",
        "| --- | --- | --- |",
        f"| Median farthest candidate (min from start) | {statistics.median(reach_near):.0f} | "
        f"{statistics.median(reach_rate):.0f} |",
        f"| Inputs where this choice gives the higher optimum (of {used}) | {worse} | {better} |",
        f"| Mean change in optimal value | | {100 * statistics.mean(gains):+.1f}% |",
    ]


def _duration(seconds: float) -> str:
    for unit, size in (("years", 365 * 86400), ("days", 86400), ("hours", 3600), ("minutes", 60)):
        if seconds >= size:
            value = seconds / size
            return f"{value:,.0f} {unit if round(value) != 1 else unit[:-1]}"
    return f"{seconds:.0f} s"


def _perm(n: int, r: int) -> int:
    out = 1
    for i in range(r):
        out *= n - i
    return out


def main() -> int:
    cat = Catalog.load(DATA, "Chicago")
    matrix = cat.load_matrix(DATA, "walking")
    print(f"matrix: {matrix.source}, {len(matrix.ids)} places", flush=True)
    q = quality(cat, matrix)
    print("quality done", flush=True)
    s, worst = scale(cat, matrix)
    print("scale done", flush=True)
    a = ablation(cat, matrix)
    print("ablation done", flush=True)
    h = hours_effect(cat, matrix)
    print("hours done", flush=True)
    sel = selection_effect(cat, matrix)
    interactive = max((n for n, t in worst.items() if t < 2.0), default=None)
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text("\n".join([
        "# Experiment results",
        "",
        f"Generated by `python experiments.py`. Data: {len(cat.attractions)} Chicago attractions, "
        f"{len(cat.plannable())} plannable; travel times: {matrix.source} ({matrix.mode}). "
        "Inputs: random start attraction, random interest weights 0 to 5, budget 4, 6 or 8 hours; fixed seeds.",
        "",
        "## 1. Quality: greedy vs exact (n = 12 candidates, 300 inputs)",
        "",
        *q,
        "",
        "Gap = 1 - greedy interest value / optimal interest value.",
        "",
        "## 2. Scale: running time as n grows (30 inputs per n)",
        "",
        *s,
        "",
        f"Largest n measured whose slowest backtracking run stayed under 2 seconds: {interactive}.",
        "",
        "## 3. Ablation: the dominance prune (n = 10, 30 inputs)",
        "",
        *a,
        "",
        "## 4. Opening hours (Saturday, start 09:00, n = 12, 300 inputs)",
        "",
        *h,
        "",
        "A plan \"breaks\" when it arrives somewhere closed for the day, or too late to finish the visit before "
        "closing. Value lost = 1 - value with hours / value without hours.",
        "",
        "## 5. Candidate selection (n = 12, 300 inputs, hours ignored)",
        "",
        *sel,
        "",
        "Both columns use the exact planner, so differences come only from which k places it may choose from.",
        "",
        f"Python {sys.version.split()[0]}; times depend on the machine.",
        "",
    ]), encoding="utf-8")
    print(OUT.read_text())
    return 0


if __name__ == "__main__":
    sys.exit(main())
