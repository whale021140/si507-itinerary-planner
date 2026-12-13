"""Opening hours: the text parser, time windows in the planners, and the start-as-first-stop / selection options."""

import random
from pathlib import Path

import pytest

from itinerary.catalog import Catalog
from itinerary.hours import describe, parse_hours, windows_on
from itinerary.interests import CATEGORIES
from itinerary.planner import (Candidate, Problem, StartNotVisitable, backtracking, brute_force, evaluate, greedy,
                               visit_start)
from itinerary.travel import TravelMatrix

DATA = Path(__file__).resolve().parents[1] / "data"
H = 60


# ---------------------------------------------------------------- parser

@pytest.mark.parametrize("text, weekday, expected", [
    ("Mon-Sat 10AM-5PM, Thu 10AM-8PM, Sun noon-5PM", 0, ((600, 1020),)),
    ("Mon-Sat 10AM-5PM, Thu 10AM-8PM, Sun noon-5PM", 3, ((600, 1200),)),  # later mention overrides
    ("Mon-Sat 10AM-5PM, Thu 10AM-8PM, Sun noon-5PM", 6, ((720, 1020),)),
    ("9AM-5PM daily, last admission 4PM; closed Dec 25", 2, ((540, 1020),)),
    ("Mon-Fri 9AM-5PM", 5, ()),  # days never named are closed
    ("10AM-5PM, closed Mon", 0, ()),
    ("10AM-5PM, closed Mon", 1, ((600, 1020),)),
    ("1:30-4PM", 4, ((810, 960),)),  # start takes the end's PM
    ("6AM-midnight", 0, ((360, 1440),)),
    ("10:30AM-5PM, Thu to 8PM; closed Thanksgiving", 3, ((630, 1200),)),
    ("10:30AM-5PM, Thu to 8PM; closed Thanksgiving", 2, ((630, 1020),)),
    ("Tu-Su 10AM-5PM", 0, ()),  # two-letter days
    ("Tu-Su 10AM-5PM", 6, ((600, 1020),)),
    ("Sun-Thu 10AM-5PM", 5, ()),
    ("Fri-Mon 10AM-5PM", 0, ((600, 1020),)),  # wraps the weekend
])
def test_parse_hours_examples(text, weekday, expected):
    hours = parse_hours(text)
    assert windows_on(hours, weekday) == expected


@pytest.mark.parametrize("text", [
    "", "By appointment", "Apr-Sep 9AM-10PM", "Box office 10AM-6PM", "Sunrise to sunset",
    "Campus: 8AM-5PM; museum: 10AM-4PM", "Grounds 7AM-7PM, office 9AM-5PM", "Hours vary",
    "Masses Sun 8AM, 10AM", "T-Sun 11AM-3PM", "M-F 9AM-5PM",
    "Wed-Sun 11AM-6PM, to 8PM Tue",  # Tuesday's opening time is not given
])
def test_parse_hours_says_unknown_instead_of_guessing(text):
    assert parse_hours(text) is None


def test_describe():
    h = parse_hours("Mon-Fri 9AM-5PM")
    assert describe(h, 0) == "09:00-17:00"
    assert describe(h, 6) == "closed"
    assert describe(None, 0) == "unknown"


def test_real_hours_parse_into_sane_windows():
    cat = Catalog.load(DATA, "Chicago")
    parsed = [h for a in cat.plannable() if (h := parse_hours(a.hours)) is not None]
    assert len(parsed) >= 50
    for h in parsed:
        for day, windows in h.items():
            assert 0 <= day <= 6
            prev = -1
            for o, c in windows:
                assert 0 <= o < c <= 24 * 60 and o >= prev
                prev = c


# ---------------------------------------------------------------- windows in the planner

def toy(minutes, cands, budget, start="S"):
    ids = [start] + [c[0] for c in cands]
    return Problem(start, tuple(Candidate(i, i, s, v, w) for i, s, v, w in cands), TravelMatrix(ids, minutes), budget)


LINE = [[0, 10, 20], [10, 0, 10], [20, 10, 0]]  # S - A - B on a line, 10 minutes apart


def test_visit_start_waits_and_respects_closing():
    c = Candidate("A", "A", 1, 30, ((60, 120), (200, 300)))
    assert visit_start(c, 10) == 60  # wait for opening
    assert visit_start(c, 90) == 90  # 90 + 30 = 120 fits exactly
    assert visit_start(c, 91) == 200  # too late for the first window, wait for the second
    assert visit_start(c, 280) is None  # closes before the visit could end
    assert visit_start(Candidate("B", "B", 1, 30), 999) == 999  # unknown hours: no constraint


def test_planner_waits_for_opening():
    p = toy(LINE, [("A", 5, 30, ((60, 600),)), ("B", 1, 30, None)], budget=600)
    it = backtracking(p)
    first = it.stops[0]
    assert first.id == "B" or first.wait >= 0
    a = next(s for s in it.stops if s.id == "A")
    assert a.begin >= 60 and a.leave <= 600
    assert {s.id for s in it.stops} == {"A", "B"}


def test_closed_place_is_never_visited():
    p = toy(LINE, [("A", 9, 30, ()), ("B", 1, 30, None)], budget=600)
    for plan in (greedy, backtracking, brute_force):
        assert plan(p).order == ("B",)
    assert evaluate(p, ["A"]) is None


def test_visit_must_end_before_closing():
    # A opens 0-45: reachable at 10, but a 40-minute visit ends at 50 > 45.
    p = toy(LINE, [("A", 9, 40, ((0, 45),)), ("B", 1, 30, None)], budget=600)
    assert "A" not in backtracking(p).order
    p2 = toy(LINE, [("A", 9, 35, ((0, 45),)), ("B", 1, 30, None)], budget=600)
    assert backtracking(p2).order == ("A", "B")


def test_order_matters_because_of_hours():
    # B closes early, A opens late: only B first then A gets both.
    p = toy(LINE, [("A", 3, 30, ((100, 300),)), ("B", 3, 30, ((0, 60),))], budget=400)
    it = backtracking(p)
    assert it.order == ("B", "A") and it.score == 6
    assert evaluate(p, ["A", "B"]) is None


def random_window_problem(rng, n):
    ids = ["S"] + [f"P{i}" for i in range(n)]
    pts = {i: (rng.uniform(0, 60), rng.uniform(0, 60)) for i in ids}
    minutes = [[round(abs(pts[a][0] - pts[b][0]) + abs(pts[a][1] - pts[b][1]), 1) for b in ids] for a in ids]
    cands = []
    for i in ids[1:]:
        visit = rng.choice([20, 30, 45, 60, 90])
        kind = rng.random()
        if kind < 0.3:
            windows = None
        elif kind < 0.4:
            windows = ()
        else:
            o = rng.randrange(0, 300, 15)
            windows = ((o, o + rng.choice([60, 120, 240])),)
            if rng.random() < 0.3:
                o2 = windows[0][1] + rng.choice([30, 60])
                windows += ((o2, o2 + 120),)
        cands.append((i, rng.randint(0, 5), visit, windows))
    return toy(minutes, cands, budget=rng.choice([180, 300, 420]))


def test_backtracking_matches_brute_force_with_windows():
    rng = random.Random(2026)
    for _ in range(150):
        p = random_window_problem(rng, n=7)
        exact, oracle = backtracking(p), brute_force(p)
        assert exact.key() == oracle.key()
        g = greedy(p)
        assert g.key() <= exact.key()
        for it in (exact, g):
            assert evaluate(p, it.order) == it
            for s in it.stops:
                c = p.by_id()[s.id]
                if c.windows is not None:
                    assert any(o - 1e-9 <= s.begin and s.leave <= cl + 1e-9 for o, cl in c.windows)


# ---------------------------------------------------------------- catalog: weekday, start stop, selection

@pytest.fixture(scope="module")
def chicago():
    cat = Catalog.load(DATA, "Chicago")
    return cat, TravelMatrix.from_straight_line(cat.places())


def test_catalog_windows_are_shifted_to_the_start_clock(chicago):
    cat, _ = chicago
    key = next(a.key for a in cat.plannable() if windows_on(cat.hours(a.key), 2))
    day = windows_on(cat.hours(key), 2)
    w = cat.windows(key, 2, start_minute=9 * H)
    assert w == tuple((o - 540, c - 540) for o, c in day if c > 540)
    assert cat.windows(key, None, 540) is None


def test_real_inputs_with_a_weekday_match_brute_force(chicago):
    cat, m = chicago
    rng = random.Random(11)
    starts = cat.plannable()
    for _ in range(30):
        weights = {c: rng.randint(0, 5) for c in CATEGORIES}
        p = cat.problem(rng.choice(starts).key, weights, rng.choice([180, 300, 480]), m, k=7,
                        weekday=rng.randrange(7), start_minute=rng.choice([8 * H, 10 * H, 14 * H]))
        assert backtracking(p).key() == brute_force(p).key()


def test_places_closed_that_day_are_not_candidates(chicago):
    cat, m = chicago
    closed = [a for a in cat.plannable() if cat.hours(a.key) and not windows_on(cat.hours(a.key), 0)]
    assert closed, "expected some place in the data to be closed on Mondays"
    weights = {c: 5 for c in CATEGORIES}
    start = next(a.key for a in cat.plannable() if a.key not in {c.key for c in closed})
    p = cat.problem(start, weights, 600, m, k=None, weekday=0)
    ids = {c.id for c in p.candidates}
    assert not ids & {c.key for c in closed}


def test_start_as_first_stop(chicago):
    cat, m = chicago
    weights = {c: 3 for c in CATEGORIES}
    start = next(a.key for a in cat.plannable() if cat.hours(a.key) is None)
    plain = cat.problem(start, weights, 300, m, k=8)
    with_start = cat.problem(start, weights, 300, m, k=8, include_start=True)
    it = backtracking(with_start)
    sv = with_start.start_visit
    assert it.stops[0].id == start and it.stops[0].arrive == 0 and it.stops[0].leave == sv.visit
    assert it.score == pytest.approx(sv.score + sum(s.score for s in it.stops[1:]))
    assert it.total_minutes <= 300
    assert backtracking(with_start).key() == brute_force(with_start).key()
    assert plain.start_visit is None and plain.candidates == with_start.candidates
    assert evaluate(with_start, it.order) == it


def test_start_that_is_closed_cannot_be_a_stop(chicago):
    cat, m = chicago
    a = next(a for a in cat.plannable() if cat.hours(a.key) and not windows_on(cat.hours(a.key), 6))
    with pytest.raises(StartNotVisitable):
        cat.problem(a.key, {c: 3 for c in CATEGORIES}, 300, m, weekday=6, include_start=True)


def test_value_rate_selection_reaches_farther_for_better_value(chicago):
    cat, m = chicago
    weights = {"museums": 5, "art": 1}
    start = cat.plannable()[0].key
    near = cat.problem(start, weights, 480, m, k=6, selection="nearest")
    rate = cat.problem(start, weights, 480, m, k=6, selection="value_rate")
    reach = lambda p: max(m.get(start, c.id) for c in p.candidates)
    per_min = lambda p: min(c.score / (m.get(start, c.id) + c.visit) for c in p.candidates)
    assert per_min(rate) >= per_min(near) - 1e-9
    assert reach(near) <= reach(rate) + 1e-9
    assert {c.id for c in rate.candidates} != {c.id for c in near.candidates}
    pool = cat.problem(start, weights, 480, m, k=None).candidates
    best6 = sorted(pool, key=lambda c: -c.score / (m.get(start, c.id) + c.visit))[:6]
    assert {c.id for c in rate.candidates} == {c.id for c in best6}
    with pytest.raises(ValueError):
        cat.problem(start, weights, 480, m, selection="random")
