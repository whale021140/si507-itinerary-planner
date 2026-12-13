from pathlib import Path

import pytest

from itinerary.catalog import Catalog
from itinerary.interests import UNPLANNABLE
from itinerary.travel import TravelMatrix

DATA = Path(__file__).resolve().parents[1] / "data"


@pytest.fixture(scope="module")
def cat():
    return Catalog.load(DATA, "Chicago")


@pytest.fixture(scope="module")
def matrix(cat):
    return TravelMatrix.from_straight_line(cat.places())


def test_committed_data_loads(cat):
    assert len(cat.attractions) > 300
    assert 200 < len(cat.plannable()) < len(cat.attractions)


def test_plannable_means_coordinates_category_and_not_an_event(cat):
    for a in cat.plannable():
        assert a.has_coords and cat.categories[a.key] and not (cat.categories[a.key] & UNPLANNABLE)


def test_coordinate_typos_are_kept_off_the_map(cat):
    # Wikivoyage lists Black Ensemble Theater at latitude 1.96 instead of 41.96 (in the Atlantic, near the equator).
    bad = next(a for a in cat.attractions if a.name == "Black Ensemble Theater")
    assert bad.lat < 10 and not cat.on_map(bad) and bad not in cat.plannable()
    assert 60 < cat.far_limit_km < 100  # 5 x p95 (about 15 km)
    assert "Black Ensemble Theater" in [a.name for a in cat.attractions if a.key in cat.far]


def test_far_limit_is_relative_to_the_city():
    from itinerary.catalog import far_limit_km
    compact = [1.0] * 95 + [2.0] * 5
    assert far_limit_km(compact) == 30  # floor
    sprawling = [float(d) for d in range(1, 101)]  # up to 100 km, p95 = 96 km
    assert far_limit_km(sprawling) == 5 * 96  # a 100 km sight stays
    with_typos = sprawling[:97] + [4000.0, 5000.0, 6000.0]  # 3% typos do not stretch the limit
    assert far_limit_km(with_typos) == 5 * 96


def start_key(cat, name):
    return next(a.key for a in cat.plannable() if a.name == name)


def test_problem_keeps_k_nearest_scored_places_and_excludes_start(cat, matrix):
    s = start_key(cat, "Millennium Park")
    p = cat.problem(s, {"museums": 5, "art": 3}, 480, matrix, k=8)
    assert len(p.candidates) == 8 and s not in [c.id for c in p.candidates]
    # value = weight (3 for art, 5 for museums) x hours visited
    assert all(any(abs(c.score - w * c.visit / 60) < 1e-6 for w in (3, 5)) for c in p.candidates)
    reach = [matrix.get(s, c.id) for c in p.candidates]
    assert reach == sorted(reach)
    # nothing left out was nearer than the farthest one kept
    kept = {c.id for c in p.candidates}
    full = cat.problem(s, {"museums": 5, "art": 3}, 480, matrix, k=None)
    assert all(matrix.get(s, c.id) >= reach[-1] for c in full.candidates if c.id not in kept)


def test_problem_drops_what_cannot_fit_alone(cat, matrix):
    s = start_key(cat, "Millennium Park")
    p = cat.problem(s, {"museums": 5}, 60, matrix, k=None)  # a museum visit alone takes 120 minutes
    assert p.candidates == ()


def test_no_interests_no_candidates(cat, matrix):
    s = start_key(cat, "Millennium Park")
    assert cat.problem(s, {}, 480, matrix).candidates == ()


def test_load_matrix_prefers_openrouteservice_file(cat, tmp_path):
    TravelMatrix.from_straight_line(cat.places()).save(tmp_path / "x.json")
    m = cat.load_matrix(tmp_path)  # no ORS file there -> straight line built on the fly
    assert m.source == "straight-line"
    ors = TravelMatrix(m.ids, m.minutes, source="openrouteservice")
    ors.save(tmp_path / "matrix_chicago_walking_ors.json")
    assert cat.load_matrix(tmp_path).source == "openrouteservice"


def test_place_minutes_override_one_place(cat):
    from itinerary.travel import TravelMatrix
    m = TravelMatrix.from_straight_line(cat.places())
    weights = {"museums": 5}
    start = start_key(cat, "Millennium Park")
    base = cat.problem(start, weights, 480, m, k=None)
    target = base.candidates[0]
    p = cat.problem(start, weights, 480, m, k=None, place_minutes={target.id: 30})
    got = {c.id: c for c in p.candidates}[target.id]
    assert got.visit == 30 and got.score == pytest.approx(5 * 30 / 60)
    others = [c for c in p.candidates if c.id != target.id]
    assert all(c.visit == {x.id: x for x in base.candidates}[c.id].visit for c in others)


def test_must_see_places_come_first_then_value(cat):
    """Lexicographic: no feasible order visits more must-see places; among those, none has more value."""
    import itertools
    import random
    from itinerary.planner import backtracking, brute_force, evaluate
    from itinerary.travel import TravelMatrix
    m = TravelMatrix.from_straight_line(cat.places())
    rng = random.Random(5)
    keys = [a.key for a in cat.plannable()]
    for _ in range(20):
        start = rng.choice(keys)
        p = cat.problem(start, {"museums": 5, "art": 3}, rng.choice([240, 360]), m, k=4,
                        must_see=rng.sample([k_ for k_ in keys if k_ != start], 2))
        best = backtracking(p)
        assert best.key() == brute_force(p).key()
        got = (sum(s.id in p.must for s in best.stops), round(p.value(best), 6))
        ids = [c.id for c in p.candidates]
        for r in range(len(ids) + 1):
            for order in itertools.permutations(ids, r):
                it = evaluate(p, order)
                if it is not None:
                    assert (sum(s.id in p.must for s in it.stops), round(p.value(it), 6)) <= got


def test_must_see_far_away_is_kept_and_own_scores_are_considered(cat):
    from itinerary.planner import backtracking
    m = cat.load_matrix(DATA, "walking")
    start = start_key(cat, "Millennium Park")
    wrigley = start_key(cat, "Wrigley Field")
    weights = {"museums": 5}
    plain = cat.problem(start, weights, 480, m)
    assert wrigley not in {c.id for c in plain.candidates}  # far away and sport scores 0
    p = cat.problem(start, weights, 480, m, must_see=[wrigley])
    best = backtracking(p)
    assert wrigley in best.order and p.must == {wrigley}
    assert p.value(best) == pytest.approx(sum(p.stop_value(s) for s in best.stops))
    own = cat.problem(start, weights, 480, m, place_weights={wrigley: 4})
    c = {x.id: x for x in own.candidates}[wrigley]
    assert c.score == pytest.approx(4 * c.visit / 60) and not own.must
    assert cat.problem(start, weights, 480, m, must_see=[start]).start_visit is not None  # a must-see start


def test_why_a_must_see_place_cannot_be_visited(cat):
    from itinerary.hours import windows_on
    m = cat.load_matrix(DATA, "walking")
    start = start_key(cat, "Millennium Park")
    closed = next(a.key for a in cat.plannable() if cat.hours(a.key) and not windows_on(cat.hours(a.key), 0))
    assert "closed" in cat.why_not_visitable(closed, start, 480, m, 0, 540, 60)
    far = start_key(cat, "Wrigley Field")
    assert "longer than your day" in cat.why_not_visitable(far, start, 60, m, None, 540, 60)
    assert cat.why_not_visitable(far, start, 480, m, None, 540, 60) is None
