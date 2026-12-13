"""Public-transit travel times from a GTFS feed (Chicago: CTA buses and 'L' trains).

openrouteservice has no transit profile, so this builds a simplified, frequency-based
transit network from the published timetable and runs Dijkstra on it:

- **Ride edges.** For every trip that runs on a typical weekday and starts inside the
  daytime window (default 10:00-16:00), each pair of consecutive stops gives a ride time;
  the median over trips is used for (route, direction, from stop, to stop).
- **Waiting.** Boarding a route at a stop costs half its headway there (departures in the
  window / window length), capped at MAX_WAIT minutes: the expected wait when arriving at
  a random time. Routes with fewer than two departures in the window are left out.
- **Walking.** From a place to any stop within ACCESS_KM, between stops within TRANSFER_KM
  (transfers, including between platforms of one station), and from a stop to a place,
  at the same straight-line walking estimate as travel.py (4.8 km/h, detour 1.25).

Nodes are stops ("on foot at the stop") and route-stops ("on this vehicle at this stop"),
so the wait is paid when boarding, not at every stop passed. The transit time between two
places is the shortest path, and never more than walking the whole way.

Simplifications, stated in SPEC.md: one typical weekday at midday (no evening or weekend
service levels), expected waits instead of real departure times, CTA only (no Metra).
"""

from __future__ import annotations

import csv
import heapq
import io
import statistics
import zipfile
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Iterable, Mapping, Optional, Sequence

from .travel import haversine_km, straight_line_minutes

ACCESS_KM = 1.0  # farthest walk from a place to a stop (about 16 minutes; Navy Pier is 0.86 km from its terminal)
TRANSFER_KM = 0.25  # farthest walk between two stops to change vehicles
MAX_WAIT = 15.0  # expected wait is capped: a very infrequent route is rarely the best choice
WINDOW = (10 * 60, 16 * 60)  # minutes after midnight; trips starting inside are used


def _rows(z: zipfile.ZipFile, name: str) -> Iterable[dict]:
    with z.open(name) as f:
        yield from csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig", newline=""))


def _minutes(hms: str) -> float:
    h, m, s = (int(x) for x in hms.strip().split(":"))
    return h * 60 + m + s / 60


def weekday_services(z: zipfile.ZipFile, day: date) -> set[str]:
    """Service ids that run on `day` (calendar.txt, then calendar_dates.txt exceptions)."""
    stamp = day.strftime("%Y%m%d")
    col = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")[day.weekday()]
    out = {r["service_id"] for r in _rows(z, "calendar.txt")
           if r[col] == "1" and r["start_date"] <= stamp <= r["end_date"]}
    if "calendar_dates.txt" in z.namelist():
        for r in _rows(z, "calendar_dates.txt"):
            if r["date"] == stamp:
                (out.add if r["exception_type"] == "1" else out.discard)(r["service_id"])
    return out


class TransitNetwork:
    """A weighted directed graph over stops and route-stops, built from one GTFS feed.

    Invariants: every edge weight is finite and >= 0; ride and wait edges only exist for
    route-directions with at least two departures in the window.
    """

    def __init__(self, stops: Mapping[str, tuple[float, float]],
                 rides: Mapping[tuple[str, str, str], float],
                 departures: Mapping[tuple[str, str], int], window_minutes: float):
        self.stops = dict(stops)
        self.node: dict[object, int] = {}
        self.adj: list[list[tuple[int, float]]] = []
        for s in self.stops:
            self._id(("S", s))
        for (pattern, a, b), minutes in rides.items():  # pattern = route + direction
            if departures.get((pattern, a), 0) < 2:
                continue
            wait = min(MAX_WAIT, window_minutes / departures[(pattern, a)] / 2)
            ra, rb = self._id(("R", pattern, a)), self._id(("R", pattern, b))
            self._edge(self._id(("S", a)), ra, wait)  # board
            self._edge(ra, rb, minutes)  # ride
            self._edge(rb, self._id(("S", b)), 0.0)  # alight
        self._walk_between_stops()

    def _id(self, key) -> int:
        if key not in self.node:
            self.node[key] = len(self.adj)
            self.adj.append([])
        return self.node[key]

    def _edge(self, a: int, b: int, w: float) -> None:
        if not (w >= 0):
            raise ValueError("edge weights must be >= 0")
        self.adj[a].append((b, w))

    def _near(self, point: tuple[float, float], km: float) -> list[tuple[str, float]]:
        """Stops within km of point, by a grid lookup (cells about TRANSFER_KM wide)."""
        cell = self._cell_deg
        gi, gj = int(point[0] / cell), int(point[1] / cell)
        reach = int(km / TRANSFER_KM) + 1
        out = []
        for di in range(-reach, reach + 1):
            for dj in range(-reach, reach + 1):
                for s in self._grid.get((gi + di, gj + dj), ()):
                    d = haversine_km(point, self.stops[s])
                    if d <= km:
                        out.append((s, d))
        return out

    def _walk_between_stops(self) -> None:
        self._cell_deg = TRANSFER_KM / 111.0  # degrees of latitude; longitude cells are narrower, so still safe
        self._grid: dict[tuple[int, int], list[str]] = defaultdict(list)
        for s, (lat, lon) in self.stops.items():
            self._grid[(int(lat / self._cell_deg), int(lon / self._cell_deg))].append(s)
        for s, p in self.stops.items():
            for t, _ in self._near(p, TRANSFER_KM):
                if t != s:
                    self._edge(self.node[("S", s)], self.node[("S", t)],
                               straight_line_minutes(p, self.stops[t], "walking"))

    def times_between(self, places: Sequence[tuple[str, float, float]],
                      progress=None) -> list[list[Optional[float]]]:
        """Minutes by transit (walk + ride + walk) between every ordered pair of places; None if unreachable.

        Places are added as nodes with walking edges to and from stops within ACCESS_KM, then one
        Dijkstra runs from each place: O(P (V + E) log V)."""
        ids = []
        for key, lat, lon in places:
            p = self._id(("P", key))
            ids.append(p)
            for s, _ in self._near((lat, lon), ACCESS_KM):
                w = straight_line_minutes((lat, lon), self.stops[s], "walking")
                self._edge(p, self.node[("S", s)], w)
                self._edge(self.node[("S", s)], p, w)
        place_nodes = set(ids)
        out = []
        for i, src in enumerate(ids):
            dist = dijkstra(self.adj, src, skip=place_nodes - {src})
            out.append([0.0 if j == i else dist.get(dst) for j, dst in enumerate(ids)])
            if progress:
                progress(i + 1, len(ids))
        return out


def dijkstra(adj: Sequence[Sequence[tuple[int, float]]], src: int, skip: set[int] = frozenset()) -> dict[int, float]:
    """Shortest distances from src with a binary heap. Nodes in `skip` are reached but never expanded,
    so a path cannot pass *through* another place (it would just be walking there and on)."""
    dist = {src: 0.0}
    heap = [(0.0, src)]
    done = set()
    while heap:
        d, u = heapq.heappop(heap)
        if u in done:
            continue
        done.add(u)
        if u in skip:
            continue
        for v, w in adj[u]:
            nd = d + w
            if nd < dist.get(v, float("inf")):
                dist[v] = nd
                heapq.heappush(heap, (nd, v))
    return dist


def network_from_gtfs(path: Path, day: date, window: tuple[int, int] = WINDOW) -> TransitNetwork:
    """Read a GTFS zip and build the network for `day` (a typical weekday) within `window`."""
    with zipfile.ZipFile(path) as z:
        services = weekday_services(z, day)
        trip_pattern = {r["trip_id"]: f'{r["route_id"]}/{r.get("direction_id", "")}'
                        for r in _rows(z, "trips.txt") if r["service_id"] in services}
        stops = {r["stop_id"]: (float(r["stop_lat"]), float(r["stop_lon"]))
                 for r in _rows(z, "stops.txt") if r.get("location_type", "0") in ("", "0")}
        legs: dict[tuple[str, str, str], list[float]] = defaultdict(list)
        departures: dict[tuple[str, str], int] = defaultdict(int)
        trip, prev, first = None, None, None
        for r in _rows(z, "stop_times.txt"):  # rows of one trip are contiguous and ordered by stop_sequence
            if r["trip_id"] not in trip_pattern:
                trip = None
                continue
            if r["trip_id"] != trip:
                trip, prev = r["trip_id"], None
                first = _minutes(r["departure_time"])
            if not (window[0] <= first < window[1]) or r["stop_id"] not in stops:
                continue
            t = _minutes(r["departure_time"])
            pattern = trip_pattern[trip]
            departures[(pattern, r["stop_id"])] += 1
            if prev is not None:
                legs[(pattern, prev[0], r["stop_id"])].append(max(0.0, _minutes(r["arrival_time"]) - prev[1]))
            prev = (r["stop_id"], t)
    rides = {k: statistics.median(v) for k, v in legs.items()}
    return TransitNetwork(stops, rides, departures, window[1] - window[0])
