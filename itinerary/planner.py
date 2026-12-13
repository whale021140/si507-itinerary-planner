"""Choose which attractions to visit, and in what order, within a time budget.

This is a small orienteering problem with time windows: maximize total value
subject to travel + waiting + visit time <= budget, where a place may only be
visited inside its opening hours. It is NP-hard, so three planners trade speed
for quality:

- `greedy`: repeatedly go to the attraction with the best value per added
  minute that still fits. O(n^2). No guarantee.
- `backtracking`: depth-first search over orders, pruned by the budget, by
  dominance, and by a fractional-knapsack upper bound. Exact. Exponential in
  the worst case, fast in practice for n up to about 18.
- `brute_force`: every subset in every order, no pruning. Exact, O(n! * e).
  Only a test oracle and a timing baseline.

Time is measured in minutes after the day's start (minute 0). Opening hours are
windows in the same clock. A visitor who arrives before a place opens waits;
the whole visit must end by closing time.

"Best" means: highest value; among equal values, least total time.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Iterable, Optional, Sequence

from .travel import TravelMatrix

EPS = 1e-9

Windows = Optional[tuple[tuple[float, float], ...]]  # None = no known hours (always open)


@dataclass(frozen=True)
class Candidate:
    """An attraction the planner may visit.

    Invariants: id non-empty; score >= 0; visit minutes > 0; every opening
    window has open < close, and windows are sorted and do not overlap.
    `windows=None` means the hours are unknown and put no constraint.
    """

    id: str
    name: str
    score: float
    visit: float
    windows: Windows = None

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("candidate id must be non-empty")
        if not (self.score >= 0 and math.isfinite(self.score)):
            raise ValueError(f"{self.name}: score must be a finite number >= 0")
        if not (self.visit > 0 and math.isfinite(self.visit)):
            raise ValueError(f"{self.name}: visit minutes must be > 0")
        if self.windows is not None:
            prev = -math.inf
            for o, c in self.windows:
                if not (o < c) or o < prev:
                    raise ValueError(f"{self.name}: opening windows must be sorted, non-overlapping, open < close")
                prev = c


def visit_start(c: Candidate, arrive: float) -> Optional[float]:
    """Earliest time at or after `arrive` when a whole visit to c fits in one opening window; None if none does."""
    if c.windows is None:
        return arrive
    for o, cl in c.windows:
        s = max(arrive, o)
        if s + c.visit <= cl + EPS:
            return s
    return None


@dataclass(frozen=True)
class Problem:
    """One planning question.

    Invariants: candidate ids are unique; the start and every candidate are in
    the matrix; the start is not a candidate; budget >= 0. If `start_visit` is
    set, its id is the start and it can be visited at minute 0 within the budget.
    The day starts at `start` at minute 0 and may end anywhere.
    """

    start: str
    candidates: tuple[Candidate, ...]
    matrix: TravelMatrix
    budget: float
    start_visit: Optional[Candidate] = None  # the start itself is visited first
    # Must-see places: their candidate scores carry `bonus` on top of their value, with bonus larger than the
    # value of every candidate together, so the best itinerary visits as many of them as fit and only then
    # maximizes value. The planners need no change; value() takes the bonus back out for display.
    must: frozenset[str] = frozenset()
    bonus: float = 0.0

    def __post_init__(self) -> None:
        ids = [c.id for c in self.candidates]
        if len(set(ids)) != len(ids):
            raise ValueError("candidate ids must be unique")
        if self.start not in self.matrix:
            raise ValueError(f"start {self.start!r} is not in the travel matrix")
        missing = [i for i in ids if i not in self.matrix]
        if missing:
            raise ValueError(f"candidates not in the travel matrix: {missing[:3]}")
        if self.start in ids:
            raise ValueError("the start cannot also be a candidate")
        if not (self.budget >= 0 and math.isfinite(self.budget)):
            raise ValueError("budget must be a finite number >= 0")
        if self.must - set(ids) - {self.start}:
            raise ValueError("every must-see place must be a candidate (or the start)")
        if self.bonus < 0 or (self.must and self.bonus <= sum(c.score - self._bonus_of(c.id) for c in self.candidates)):
            raise ValueError("the must-see bonus must exceed the value of all candidates together")
        if self.start_visit is not None:
            if self.start_visit.id != self.start:
                raise ValueError("start_visit must be the start")
            s = visit_start(self.start_visit, 0.0)
            if s is None or s + self.start_visit.visit > self.budget + EPS:
                raise StartNotVisitable(f"{self.start_visit.name} cannot be visited at the start of the day")

    def by_id(self) -> dict[str, Candidate]:
        return {c.id: c for c in self.candidates}

    def _bonus_of(self, pid: str) -> float:
        return self.bonus if pid in self.must else 0.0

    def stop_value(self, stop: "Stop") -> float:
        """A stop's interest value without the must-see bonus."""
        return stop.score - self._bonus_of(stop.id)

    def value(self, itinerary: "Itinerary") -> float:
        """An itinerary's interest value without the must-see bonus."""
        return sum(self.stop_value(s) for s in itinerary.stops)


class StartNotVisitable(ValueError):
    """The start was asked to be the first stop, but it is closed or does not fit the budget."""


@dataclass(frozen=True)
class Stop:
    id: str
    name: str
    arrive: float  # minutes after the start
    leave: float
    score: float
    wait: float = 0.0  # minutes spent waiting for the place to open

    @property
    def begin(self) -> float:
        return self.arrive + self.wait


@dataclass(frozen=True)
class Itinerary:
    """An ordered visit plan.

    Invariants: no attraction twice; for each stop wait >= 0 and
    arrive + wait <= leave; each stop is reached no earlier than the previous
    one is left; total_minutes is the last departure (0 for an empty plan);
    score is the sum of stop scores.
    """

    stops: tuple[Stop, ...] = ()
    score: float = 0.0
    total_minutes: float = 0.0

    def __post_init__(self) -> None:
        ids = [s.id for s in self.stops]
        if len(set(ids)) != len(ids):
            raise ValueError("an itinerary cannot visit an attraction twice")
        prev = 0.0
        for s in self.stops:
            if s.wait < -EPS or s.arrive < prev - EPS or s.leave < s.begin - EPS:
                raise ValueError("stop times must be non-decreasing")
            prev = s.leave
        if abs(self.total_minutes - prev) > 1e-6:
            raise ValueError("total_minutes must equal the last departure")
        if abs(self.score - sum(s.score for s in self.stops)) > 1e-6:
            raise ValueError("score must equal the sum of stop scores")

    @property
    def order(self) -> tuple[str, ...]:
        return tuple(s.id for s in self.stops)

    def key(self) -> tuple[float, float]:
        """Sort key: larger is better (more score, then less time)."""
        return (round(self.score, 9), -round(self.total_minutes, 9))


def _opening(problem: Problem) -> tuple[float, list[Stop]]:
    """Time and stops after the optional first visit to the start."""
    sv = problem.start_visit
    if sv is None:
        return 0.0, []
    s = visit_start(sv, 0.0)
    assert s is not None  # checked by Problem
    leave = s + sv.visit
    return leave, [Stop(sv.id, sv.name, 0.0, round(leave, 6), sv.score, round(s, 6))]


def evaluate(problem: Problem, order: Sequence[str]) -> Optional[Itinerary]:
    """Time out a given order (waiting for opening times as needed). None if it repeats a place,
    names an unknown place, visits a place outside its opening hours, or exceeds the budget.
    A leading start id is allowed when the start is visited first."""
    order = list(order)
    if problem.start_visit is not None and order[:1] == [problem.start]:
        order = order[1:]
    cands = problem.by_id()
    if len(set(order)) != len(order) or any(o not in cands for o in order):
        return None
    t, stops = _opening(problem)
    here = problem.start
    for pid in order:
        c = cands[pid]
        arrive = t + problem.matrix.get(here, pid)
        begin = visit_start(c, arrive)
        if begin is None:
            return None
        t = begin + c.visit
        if t > problem.budget + EPS:
            return None
        stops.append(Stop(pid, c.name, round(arrive, 6), round(t, 6), c.score, round(begin - arrive, 6)))
        here = pid
    return Itinerary(tuple(stops), sum(s.score for s in stops), round(t, 6))


def _better(a: Itinerary, b: Optional[Itinerary]) -> bool:
    return b is None or a.key() > b.key()


def _step(problem: Problem, here: str, t: float, c: Candidate) -> Optional[float]:
    """Minutes added by going from `here` (at time t) to c and visiting it, or None if it cannot be done."""
    begin = visit_start(c, t + problem.matrix.get(here, c.id))
    if begin is None:
        return None
    finish = begin + c.visit
    if finish > problem.budget + EPS:
        return None
    return finish - t


# ---------------------------------------------------------------- greedy

def greedy(problem: Problem) -> Itinerary:
    """Best-ratio heuristic. Each step picks the candidate maximizing
    score / (travel + wait + visit) among those that still fit; ties go to the
    shorter added time, then the smaller id. O(n^2) matrix lookups."""
    remaining = {c.id: c for c in problem.candidates if c.score > 0}
    order: list[str] = []
    t, _ = _opening(problem)
    here = problem.start
    while True:
        best, best_key, best_added = None, None, 0.0
        for c in remaining.values():
            added = _step(problem, here, t, c)
            if added is None:
                continue
            key = (c.score / added, -added, _neg_str(c.id))
            if best_key is None or key > best_key:
                best, best_key, best_added = c, key, added
        if best is None:
            break
        t += best_added
        order.append(best.id)
        here = best.id
        del remaining[best.id]
    result = evaluate(problem, order)
    assert result is not None
    return result


def _neg_str(s: str) -> tuple[int, ...]:
    """Order strings descending inside a max() so the smaller id wins ties."""
    return tuple(-ord(ch) for ch in s)


# ---------------------------------------------------------------- backtracking

@dataclass
class SearchStats:
    nodes: int = 0  # partial itineraries expanded
    pruned_by_bound: int = 0
    pruned_by_dominance: int = 0


def _min_in(problem: Problem) -> dict[str, float]:
    """Cheapest travel into each candidate from the start or any other candidate."""
    ids = [problem.start] + [c.id for c in problem.candidates]
    out = {}
    for c in problem.candidates:
        out[c.id] = min(problem.matrix.get(o, c.id) for o in ids if o != c.id)
    return out


def score_upper_bound(items: Iterable[tuple[float, float]], capacity: float) -> float:
    """Fractional knapsack: the most score obtainable from (score, cost) items with total cost <= capacity,
    allowing fractions. Never less than the best whole-item choice, so it is a safe bound for pruning."""
    total, cap = 0.0, capacity
    for score, cost in sorted(items, key=lambda sc: sc[0] / sc[1], reverse=True):
        if cap <= EPS:
            break
        if cost <= cap:
            total += score
            cap -= cost
        else:
            total += score * cap / cost
            break
    return total


def backtracking(problem: Problem, stats: Optional[SearchStats] = None, dominance: bool = True) -> Itinerary:
    """Exact search: depth-first over orders with three prunes.

    1. Budget and hours: a candidate is tried only if travel, any wait for
       opening, and the visit still fit before closing and within the budget.
    2. Dominance: two partial itineraries that visited the same set and stand
       at the same place have the same score and the same future options, and
       the earlier one can do anything the later one can (it may wait). A memo
       maps (visited set, place) to the least time seen; a branch that arrives
       no earlier is cut.
    3. Bound: each unvisited candidate costs at least visit + (cheapest way in),
       since waiting only adds time, so a fractional knapsack over those costs
       bounds the score still reachable. A branch is cut when even that bound
       cannot beat the best itinerary found, or can only tie it while already
       using more time.

    Children are tried best ratio first, and the search starts from the greedy
    itinerary, so good solutions are found early and the bound bites sooner.
    `dominance=False` switches prune 2 off; it exists only to measure what that prune buys.
    """
    stats = stats if stats is not None else SearchStats()
    cands = [c for c in problem.candidates if c.score > 0]
    min_in = _min_in(problem)
    cost = {c.id: c.visit + min_in[c.id] for c in cands}
    t0, opening_stops = _opening(problem)
    base = sum(s.score for s in opening_stops)
    best = greedy(problem)
    best_score, best_time = best.score, best.total_minutes
    best_order = tuple(o for o in best.order if not (problem.start_visit and o == problem.start))

    order: list[str] = []
    used: set[str] = set()
    bit = {c.id: 1 << i for i, c in enumerate(cands)}
    seen: dict[tuple[int, str], float] = {}

    def dfs(here: str, t: float, score: float, mask: int) -> None:
        nonlocal best_score, best_time, best_order
        prev = seen.get((mask, here)) if dominance else None
        if prev is not None and t >= prev - EPS:
            stats.pruned_by_dominance += 1
            return
        seen[(mask, here)] = t
        stats.nodes += 1
        if score > best_score + EPS or (abs(score - best_score) <= EPS and t < best_time - EPS):
            best_score, best_time, best_order = score, t, tuple(order)
        left = problem.budget - t
        options = []
        for c in cands:
            if c.id in used:
                continue
            added = _step(problem, here, t, c)
            if added is not None:
                options.append((c, added))
        if not options:
            return
        bound = score + score_upper_bound(((c.score, cost[c.id]) for c, _ in options), left)
        if bound < best_score - EPS or (bound <= best_score + EPS and t >= best_time - EPS):
            stats.pruned_by_bound += 1
            return
        options.sort(key=lambda ca: (-ca[0].score / ca[1], ca[1], ca[0].id))
        for c, added in options:
            used.add(c.id)
            order.append(c.id)
            dfs(c.id, t + added, score + c.score, mask | bit[c.id])
            order.pop()
            used.discard(c.id)

    dfs(problem.start, t0, base, 0)
    result = evaluate(problem, best_order)
    assert result is not None
    return result


# ---------------------------------------------------------------- brute force (oracle)

BRUTE_FORCE_LIMIT = 9


def brute_force(problem: Problem, limit: int = BRUTE_FORCE_LIMIT) -> Itinerary:
    """Try every subset in every order (sum over r of n!/(n-r)! orders). Refuses n > limit."""
    cands = [c.id for c in problem.candidates]
    if len(cands) > limit:
        raise ValueError(f"brute force is limited to {limit} candidates, got {len(cands)}")
    best: Optional[Itinerary] = None
    for r in range(len(cands) + 1):
        for perm in itertools.permutations(cands, r):
            it = evaluate(problem, perm)
            if it is not None and _better(it, best):
                best = it
    assert best is not None  # the empty order always fits
    return best


PLANNERS = {"greedy": greedy, "backtracking": backtracking}
