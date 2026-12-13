import math

import pytest

from itinerary.interests import (FALLBACK_VISIT_MINUTES, categorize, interest_score, visit_minutes)
from itinerary.models import Attraction
from itinerary.travel import ORS_MAX_ELEMENTS, TravelMatrix, haversine_km, straight_line_minutes


def att(name, section="", types=()):
    return Attraction(name=name, kind="see", district="D", section=section, types=tuple(types))


# ---------------------------------------------------------------- interests

def test_types_section_and_name_all_count():
    assert {"museums", "art"} <= categorize(att("Art Institute of Chicago", "Museums and galleries", ["art museum"]))
    assert "performing_arts" in categorize(att("Steppenwolf", "Theaters"))
    assert "parks_nature" in categorize(att("Lincoln Park Zoo"))


def test_word_boundaries_avoid_substring_matches():
    # "Parking garage" is not a park; "Startup Hub" does not contain the word "art"
    assert "parks_nature" not in categorize(att("Parking garage"))
    assert "art" not in categorize(att("Startup Hub"))


def test_unmatched_place_is_other():
    assert categorize(att("Co-Prosperity Sphere")) == frozenset({"other"})


def test_park_in_a_name_counts_only_as_the_last_word():
    assert categorize(att("Hyde Park Art Center")) == frozenset({"art"})
    assert "parks_nature" in categorize(att("Grant Park"))
    assert "parks_nature" in categorize(att("Some Place", section="Parks and monuments"))


def test_score_is_highest_weight_and_events_score_zero():
    assert interest_score(frozenset({"museums", "art"}), {"museums": 2, "art": 5}) == 5
    assert interest_score(frozenset({"museums"}), {}) == 0
    assert interest_score(frozenset({"events", "art"}), {"art": 5}) == 0


def test_visit_minutes_takes_the_longest_category_and_overrides():
    assert visit_minutes(frozenset({"museums", "architecture"})) == 120
    assert visit_minutes(frozenset({"museums"}), {"museums": 60}) == 60
    assert visit_minutes(frozenset()) == FALLBACK_VISIT_MINUTES
    assert visit_minutes(frozenset({"other"})) == 45


# ---------------------------------------------------------------- distances

def test_haversine_one_degree_of_latitude():
    assert haversine_km((0, 0), (1, 0)) == pytest.approx(111.19, abs=0.01)
    assert haversine_km((41.88, -87.62), (41.88, -87.62)) == 0


def test_haversine_known_chicago_distance_and_symmetry():
    union_station, millennium_park = (41.8786, -87.6403), (41.8826, -87.6226)
    d = haversine_km(union_station, millennium_park)
    assert 1.4 < d < 1.6
    assert d == pytest.approx(haversine_km(millennium_park, union_station))


def test_straight_line_minutes_walking():
    # 1 km at 4.8 km/h with a 1.25 detour = 15.6 minutes
    one_km_north = (41.88 + 1 / 111.19, -87.62)
    assert straight_line_minutes((41.88, -87.62), one_km_north) == pytest.approx(15.6, abs=0.1)


# ---------------------------------------------------------------- TravelMatrix

PLACES = [("a", 41.88, -87.62), ("b", 41.89, -87.62), ("c", 41.88, -87.64)]


def test_straight_line_matrix_invariants():
    m = TravelMatrix.from_straight_line(PLACES)
    assert m.get("a", "a") == 0 and m.get("a", "b") == pytest.approx(m.get("b", "a"))
    assert all(v >= 0 for row in m.minutes for v in row)


@pytest.mark.parametrize("ids,mins", [
    (["a", "a"], [[0, 1], [1, 0]]),          # duplicate ids
    (["a", "b"], [[0, 1]]),                  # not square
    (["a", "b"], [[0, -1], [1, 0]]),         # negative
    (["a", "b"], [[0, math.nan], [1, 0]]),   # NaN
    (["a", "b"], [[1, 1], [1, 0]]),          # non-zero diagonal
])
def test_matrix_rejects_bad_tables(ids, mins):
    with pytest.raises(ValueError):
        TravelMatrix(ids, mins)


def test_save_and_load_round_trip(tmp_path):
    m = TravelMatrix.from_straight_line(PLACES, "driving")
    m.save(tmp_path / "m.json")
    back = TravelMatrix.load(tmp_path / "m.json")
    assert back.ids == m.ids and back.minutes == m.minutes and back.mode == "driving"


def test_openrouteservice_chunks_and_null_fallback():
    calls = []

    def fake_post(url, body, key):
        calls.append(body)
        n = len(body["locations"])
        assert len(body["sources"]) * n <= ORS_MAX_ELEMENTS
        assert body["locations"][0] == [PLACES[0][2], PLACES[0][1]]  # [lon, lat]
        rows = []
        for i in body["sources"]:
            rows.append([None if (i, j) == (0, 2) else 60.0 * (i + j) for j in range(n)])
        return {"durations": rows}

    m = TravelMatrix.from_openrouteservice(PLACES, api_key="k", post=fake_post, pause=0)
    assert m.source == "openrouteservice" and m.fallback_cells == 1
    assert m.get("a", "b") == 1.0 and m.get("b", "c") == 3.0       # seconds -> minutes
    assert m.get("a", "c") == pytest.approx(straight_line_minutes(PLACES[0][1:], PLACES[2][1:]), abs=0.01)
    assert m.get("b", "b") == 0
    assert sum(len(b["sources"]) for b in calls) == 3
    d = TravelMatrix.from_openrouteservice(PLACES, "driving", api_key="k", post=fake_post, pause=0)
    assert d.get("a", "b") == 1.0 + 8.0  # routed driving legs add parking time
    assert d.get("a", "c") == pytest.approx(straight_line_minutes(PLACES[0][1:], PLACES[2][1:], "driving"), abs=0.01)
    assert d.get("b", "b") == 0


def test_openrouteservice_needs_a_key(monkeypatch):
    monkeypatch.delenv("ORS_API_KEY", raising=False)
    with pytest.raises(RuntimeError):
        TravelMatrix.from_openrouteservice(PLACES, post=lambda *a: pytest.fail("no request expected"))


def test_ors_post_falls_back_to_legacy_host(monkeypatch):
    import io
    import urllib.error

    from itinerary import travel

    seen = []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake_urlopen(req, timeout):
        seen.append(req.full_url)
        if "api.heigit.org" in req.full_url:
            raise urllib.error.HTTPError(req.full_url, 403, "disallowed", {}, None)
        return Resp(b'{"durations": [[0]]}')

    monkeypatch.setattr(travel.urllib.request, "urlopen", fake_urlopen)
    out = travel._ors_post(travel.ORS_URL.format(profile="foot-walking"), {}, "k")
    assert out == {"durations": [[0]]}
    assert seen == [travel.ORS_URL.format(profile="foot-walking"), travel.ORS_LEGACY_URL.format(profile="foot-walking")]
