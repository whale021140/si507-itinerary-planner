"""Transit network from a tiny hand-made GTFS feed, the walk-or-ride matrix, and the travel-mode loader."""

import zipfile
from datetime import date
from pathlib import Path

import pytest

from itinerary.catalog import Catalog
from itinerary.transit import dijkstra, network_from_gtfs, weekday_services
from itinerary.travel import TravelMatrix, straight_line_minutes

DATA = Path(__file__).resolve().parents[1] / "data"
WED = date(2026, 12, 16)

# One bus line going north along a street: stops A, B, C about 1.1 km apart, every 10 minutes all day,
# 4 minutes between stops. A second line (Saturday only) must be ignored on a Wednesday.
STOPS = {"A": (41.880, -87.630), "B": (41.890, -87.630), "C": (41.900, -87.630)}


def make_feed(path: Path) -> Path:
    trips, times = ["route_id,service_id,trip_id,direction_id"], ["trip_id,arrival_time,departure_time,stop_id,stop_sequence"]
    for n in range(36):  # every 10 minutes from 10:00 to 15:50, the whole daytime window
        t = f"n{n}"
        trips.append(f"1,WK,{t},0")
        for seq, (stop, minute) in enumerate((("A", 0), ("B", 4), ("C", 8))):
            at = 600 + 10 * n + minute
            hhmm = f"{at // 60:02d}:{at % 60:02d}:00"
            times.append(f"{t},{hhmm},{hhmm},{stop},{seq + 1}")
    trips.append("2,SAT,s0,0")
    times += ["s0,10:00:00,10:00:00,A,1", "s0,10:01:00,10:01:00,C,2"]  # an impossibly fast Saturday express
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("calendar.txt", "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,"
                                   "start_date,end_date\nWK,1,1,1,1,1,0,0,20260101,20271231\n"
                                   "SAT,0,0,0,0,0,1,0,20260101,20271231\n")
        z.writestr("stops.txt", "stop_id,stop_name,stop_lat,stop_lon\n" +
                   "".join(f"{s},{s},{lat},{lon}\n" for s, (lat, lon) in STOPS.items()))
        z.writestr("trips.txt", "\n".join(trips) + "\n")
        z.writestr("stop_times.txt", "\n".join(times) + "\n")
    return path


def test_weekday_services(tmp_path):
    with zipfile.ZipFile(make_feed(tmp_path / "f.zip")) as z:
        assert weekday_services(z, WED) == {"WK"}
        assert weekday_services(z, date(2026, 12, 19)) == {"SAT"}


def test_ride_time_includes_expected_wait_and_walks(tmp_path):
    net = network_from_gtfs(make_feed(tmp_path / "f.zip"), WED)
    places = [("p", 41.8805, -87.630), ("q", 41.8995, -87.630)]  # next to stop A and stop C
    t = net.times_between(places)
    walk_in = straight_line_minutes(places[0][1:], STOPS["A"], "walking")
    walk_out = straight_line_minutes(STOPS["C"], places[1][1:], "walking")
    expected = walk_in + 10 / 2 + 8 + walk_out  # walk, half the 10-minute headway, 8 min ride, walk
    assert t[0][1] == pytest.approx(expected, abs=0.01)
    assert t[0][0] == 0
    assert t[1][0] is None  # the line only runs north: no way back by bus (the matrix then walks)


def test_dijkstra_does_not_pass_through_skipped_nodes():
    adj = [[(1, 1.0)], [(2, 1.0)], []]
    assert dijkstra(adj, 0) == {0: 0.0, 1: 1.0, 2: 2.0}
    assert 2 not in dijkstra(adj, 0, skip={1})


def test_fastest_takes_the_quicker_mode_per_leg():
    walk = TravelMatrix(["a", "b", "c"], [[0, 5, 60], [5, 0, 50], [60, 50, 0]], mode="walking")
    ride = TravelMatrix(["a", "b", "c", "d"], [[0, 12, 20, 9], [12, 0, 18, 9], [20, 18, 0, 9], [9, 9, 9, 0]],
                        mode="driving")
    m = TravelMatrix.fastest([walk, ride], "walk_ride", "test")
    assert m.ids == ["a", "b", "c"]  # only places every matrix covers
    assert m.get("a", "b") == 5 and m.get("a", "c") == 20


@pytest.fixture(scope="module")
def cat():
    return Catalog.load(DATA, "Chicago")


def test_committed_travel_modes(cat):
    walk = cat.load_matrix(DATA, "walking")
    for mode in ("walk_ride", "transit"):
        m = cat.load_matrix(DATA, mode)
        assert m.mode == mode
        for a in m.ids[:40]:
            for b in m.ids[:40]:
                assert m.get(a, b) <= walk.get(a, b) + 1e-6  # never slower than walking the whole way
    transit = cat.load_matrix(DATA, "transit")
    assert transit.source == "CTA timetable"
    assert {a.key for a in cat.plannable()} <= set(transit.ids)
    with pytest.raises(ValueError):
        cat.load_matrix(DATA, "teleport")


def test_misplaced_listings_are_off_the_map(cat):
    names = sorted(cat.by_key[k].name for k in cat.far)
    # 1.96 instead of 41.96; a cemetery placed in Lake Michigan; the Midway Plaisance put in Austin, 18 km away
    assert names == ["Black Ensemble Theater", "Graceland Cemetery", "Midway Park"]
