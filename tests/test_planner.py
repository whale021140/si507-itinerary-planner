"""Planner tests. The key ones compare against an exhaustive oracle, so a planner
that returns a valid but non-optimal itinerary fails."""

import random
from pathlib import Path

import pytest

from itinerary.catalog import Catalog
from itinerary.interests import CATEGORIES
from itinerary.planner import (Candidate, Itinerary, Problem, SearchStats, Stop, backtracking, brute_force,
                               evaluate, greedy, score_upper_bound)
from itinerary.travel import TravelMatrix

DATA = Path(__file__).resolve().parents[1] / "data"


def toy(minutes, cands, budget, start="S"):
    ids = [start] + [c[0] for c in cands]
    return Problem(start, tuple(Candidate(i, i, s, v) for i, s, v in cands),
                   TravelMatrix(ids, minutes), budget)


# A trap for greedy: A has the best ratio from S, but it sits far from B and C.
# Greedy takes A (score 5) and then nothing else fits; the optimum is B then C (score 8).
TRAP = toy(
    #        S    A    B    C
    [[0, 5, 20, 25],      # S
     [5, 0, 90, 90],      # A
     [20, 90, 0, 5],      # B
     [25, 90, 5, 0]],     # C
    [("A", 5, 10), ("B", 4, 30), ("C", 4, 30)],
    budget=100,
)


def test_greedy_falls_into_the_trap_and_exact_planners_do_not():
    assert greedy(TRAP).order == ("A",) and greedy(TRAP).score == 5
    for planner in (backtracking, brute_force):
        best = planner(TRAP)
        assert best.order == ("B", "C") and best.score == 8 and best.total_minutes == 85


def test_greedy_ratio_counts_travel_time():
    # X: 3 points for 50 min travel + 10 visit (0.05/min); Y: 2 points for 1 + 30 (0.065/min) -> Y first
    p = toy([[0, 50, 1], [50, 0, 50], [1, 50, 0]], [("X", 3, 10), ("Y", 2, 30)], budget=500)
    assert greedy(p).order == ("Y", "X")


def test_ties_prefer_less_time():
    p = toy([[0, 10, 40], [10, 0, 10], [40, 10, 0]], [("X", 3, 10), ("Y", 3, 10)], budget=100)
    # X then Y = 10+10+10+10 = 40 minutes; Y then X = 40+10+10+10 = 70
    assert backtracking(p).order == ("X", "Y") and brute_force(p).total_minutes == 40


def test_budget_zero_gives_empty_plan():
    p = toy([[0, 1], [1, 0]], [("A", 5, 10)], budget=0)
    for planner in (greedy, backtracking, brute_force):
        assert planner(p) == Itinerary()


def test_zero_score_places_are_never_visited():
    p = toy([[0, 1, 1], [1, 0, 1], [1, 1, 0]], [("A", 0, 5), ("B", 2, 5)], budget=100)
    for planner in (greedy, backtracking, brute_force):
        assert planner(p).order == ("B",)


def test_exact_fit_is_allowed():
    p = toy([[0, 10], [10, 0]], [("A", 1, 50)], budget=60)
    assert backtracking(p).order == ("A",)
    assert evaluate(p, ["A"]).total_minutes == 60


# ---------------------------------------------------------------- real Chicago data

@pytest.fixture(scope="module")
def chicago():
    cat = Catalog.load(DATA, "Chicago")
    return cat, TravelMatrix.from_straight_line(cat.places())


def random_problems(chicago, n, count, seed):
    cat, m = chicago
    rng = random.Random(seed)
    starts = cat.plannable()
    for _ in range(count):
        weights = {c: rng.randint(0, 5) for c in CATEGORIES}
        yield cat.problem(rng.choice(starts).key, weights, rng.choice([180, 300, 480]), m, k=n)


def test_backtracking_matches_brute_force_on_real_inputs(chicago):
    for p in random_problems(chicago, n=7, count=40, seed=7):
        assert backtracking(p).key() == brute_force(p).key()


def test_every_plan_fits_the_budget_and_is_consistent(chicago):
    for p in random_problems(chicago, n=12, count=60, seed=11):
        for planner in (greedy, backtracking):
            it = planner(p)
            assert it.total_minutes <= p.budget + 1e-9
            assert evaluate(p, it.order) == it  # times recomputed from the matrix agree


def test_greedy_never_beats_backtracking_and_sometimes_loses(chicago):
    losses = 0
    for p in random_problems(chicago, n=10, count=80, seed=3):
        g, b = greedy(p), backtracking(p)
        assert g.key() <= b.key()
        losses += g.score < b.score
    assert losses > 0  # on real data the heuristic is not always optimal


def test_both_prunes_fire_on_real_searches(chicago):
    stats = SearchStats()
    for p in random_problems(chicago, n=12, count=10, seed=5):
        backtracking(p, stats)
    assert stats.pruned_by_bound > 0 and stats.pruned_by_dominance > 0


# ---------------------------------------------------------------- pieces

def test_fractional_bound_is_never_below_the_best_whole_choice():
    rng = random.Random(0)
    for _ in range(200):
        items = [(rng.randint(0, 5), rng.randint(1, 60)) for _ in range(6)]
        cap = rng.randint(0, 150)
        best_whole = 0
        for mask in range(1 << 6):
            chosen = [items[i] for i in range(6) if mask >> i & 1]
            if sum(c for _, c in chosen) <= cap:
                best_whole = max(best_whole, sum(s for s, _ in chosen))
        assert score_upper_bound(items, cap) >= best_whole - 1e-9


def test_fractional_bound_example():
    assert score_upper_bound([(4, 10), (6, 30)], 20) == pytest.approx(4 + 6 * 10 / 30)


def test_evaluate_rejects_repeats_unknowns_and_overruns():
    assert evaluate(TRAP, ["A", "A"]) is None
    assert evaluate(TRAP, ["Z"]) is None
    assert evaluate(TRAP, ["A", "B"]) is None  # 5+10+90+30 = 135 > 100


def test_brute_force_refuses_large_inputs():
    ids = ["S"] + [f"c{i}" for i in range(10)]
    m = TravelMatrix(ids, [[0 if i == j else 1 for j in range(11)] for i in range(11)])
    p = Problem("S", tuple(Candidate(f"c{i}", "x", 1, 1) for i in range(10)), m, 100)
    with pytest.raises(ValueError):
        brute_force(p)


@pytest.mark.parametrize("stops,score,total", [
    ((Stop("a", "a", 0, 10, 1), Stop("a", "a", 10, 20, 1)), 2, 20),   # repeat
    ((Stop("a", "a", 10, 5, 1),), 1, 5),                              # leaves before arriving
    ((Stop("a", "a", 0, 10, 1), Stop("b", "b", 5, 15, 1)), 2, 15),    # overlaps
    ((Stop("a", "a", 0, 10, 1),), 3, 10),                             # wrong score
    ((Stop("a", "a", 0, 10, 1),), 1, 11),                             # wrong total
])
def test_itinerary_invariants(stops, score, total):
    with pytest.raises(ValueError):
        Itinerary(stops, score, total)


@pytest.mark.parametrize("kwargs", [
    dict(start="A"),                       # start is a candidate
    dict(budget=-1),
    dict(start="nowhere"),
])
def test_problem_invariants(kwargs):
    base = dict(start="S", candidates=TRAP.candidates, matrix=TRAP.matrix, budget=100)
    base.update(kwargs)
    with pytest.raises(ValueError):
        Problem(**base)


@pytest.mark.parametrize("bad", [dict(score=-1), dict(visit=0), dict(id="")])
def test_candidate_invariants(bad):
    args = dict(id="a", name="a", score=1, visit=10)
    args.update(bad)
    with pytest.raises(ValueError):
        Candidate(**args)
