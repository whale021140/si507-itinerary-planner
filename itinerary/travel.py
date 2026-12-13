"""Travel times between places.

`TravelMatrix` holds minutes from every place to every other place. It is built
once, saved to data/, and read by the planners. Two ways to build it:

- `from_openrouteservice`: real walking or driving times from the
  openrouteservice Matrix API (needs a free key in ORS_API_KEY).
- `from_straight_line`: great-circle distance times a detour factor, divided
  by a speed. No network, no key. Used when the ORS file is missing, and for
  any cell ORS could not route.
"""

from __future__ import annotations

import json
import math
import os
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

EARTH_RADIUS_KM = 6371.0088

# mode -> (km per hour, detour factor, fixed minutes per leg)
STRAIGHT_LINE_MODES: dict[str, tuple[float, float, float]] = {
    "walking": (4.8, 1.25, 0.0),
    "driving": (24.0, 1.35, 8.0),  # city traffic plus parking
}

ORS_PROFILES = {"walking": "foot-walking", "driving": "driving-car"}
# Minutes added to every routed leg: ORS gives door-to-door road time, but a driver also has to
# find parking and walk to the entrance. Same as the fixed part of the straight-line estimate.
ORS_LEG_OVERHEAD = {mode: fixed for mode, (_, _, fixed) in STRAIGHT_LINE_MODES.items()}
# api.openrouteservice.org is being retired in favour of api.heigit.org; try the new host first.
ORS_URL = "https://api.heigit.org/openrouteservice/v2/matrix/{profile}"
ORS_LEGACY_URL = "https://api.openrouteservice.org/v2/matrix/{profile}"
ORS_MAX_ELEMENTS = 3500  # sources x destinations per request on the free plan


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    """Great-circle distance in km between two (lat, lon) points."""
    lat1, lon1, lat2, lon2 = map(math.radians, (*a, *b))
    h = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(min(1.0, h)))


def straight_line_minutes(a: tuple[float, float], b: tuple[float, float], mode: str = "walking") -> float:
    if a == b:
        return 0.0
    speed, detour, fixed = STRAIGHT_LINE_MODES[mode]
    return haversine_km(a, b) * detour / speed * 60 + fixed


@dataclass
class TravelMatrix:
    """Travel minutes between named places.

    Invariants (checked in __post_init__):
    - `ids` are unique and `minutes` is a square len(ids) x len(ids) table
    - every entry is a finite number >= 0
    - the diagonal is 0 (staying put costs nothing)
    Entries need not be symmetric: walking routes can differ by direction.
    """

    ids: list[str]
    minutes: list[list[float]]
    mode: str = "walking"
    source: str = "straight-line"  # or "openrouteservice", "CTA timetable"
    fallback_cells: int = 0  # cells ORS could not route, filled by straight line

    def __post_init__(self) -> None:
        n = len(self.ids)
        if len(set(self.ids)) != n:
            raise ValueError("place ids must be unique")
        if len(self.minutes) != n or any(len(row) != n for row in self.minutes):
            raise ValueError("minutes must be a square table matching ids")
        for i, row in enumerate(self.minutes):
            for j, v in enumerate(row):
                if not (isinstance(v, (int, float)) and math.isfinite(v) and v >= 0):
                    raise ValueError(f"bad travel time {v!r} from {self.ids[i]} to {self.ids[j]}")
            if row[i] != 0:
                raise ValueError(f"travel time from {self.ids[i]} to itself must be 0")
        self._index = {pid: i for i, pid in enumerate(self.ids)}

    def __contains__(self, pid: str) -> bool:
        return pid in self._index

    def index(self, pid: str) -> int:
        return self._index[pid]

    def get(self, a: str, b: str) -> float:
        return self.minutes[self._index[a]][self._index[b]]

    # ------------------------------------------------------------ building

    @classmethod
    def fastest(cls, matrices: Sequence["TravelMatrix"], mode: str, source: str) -> "TravelMatrix":
        """Cell by cell, the quickest of several matrices (e.g. walk or take a taxi, whichever is faster),
        over the places all of them cover. A leg's mode can be recovered by comparing with each input."""
        ids = [pid for pid in matrices[0].ids if all(pid in m for m in matrices)]
        mins = [[min(m.get(a, b) for m in matrices) for b in ids] for a in ids]
        return cls(ids, mins, mode=mode, source=source,
                   fallback_cells=max(m.fallback_cells for m in matrices))

    @classmethod
    def from_straight_line(cls, places: Sequence[tuple[str, float, float]], mode: str = "walking") -> "TravelMatrix":
        """places = [(id, lat, lon), ...]"""
        ids = [p[0] for p in places]
        pts = [(p[1], p[2]) for p in places]
        mins = [[round(straight_line_minutes(a, b, mode), 2) for b in pts] for a in pts]
        return cls(ids, mins, mode=mode, source="straight-line")

    @classmethod
    def from_openrouteservice(
        cls,
        places: Sequence[tuple[str, float, float]],
        mode: str = "walking",
        api_key: Optional[str] = None,
        post: Optional[Callable[[str, dict, str], dict]] = None,
        progress: Callable[[str], None] = lambda s: None,
        pause: float = 1.6,
    ) -> "TravelMatrix":
        """Ask ORS for every pair, in chunks of rows that stay under the element limit.

        A cell ORS returns as null (no route) is filled by the straight-line estimate and counted.
        Routed driving legs get ORS_LEG_OVERHEAD minutes for parking.
        """
        key = api_key or os.environ.get("ORS_API_KEY", "")
        if not key:
            raise RuntimeError("ORS_API_KEY is not set")
        post = post or _ors_post
        n = len(places)
        locations = [[p[2], p[1]] for p in places]  # ORS wants [lon, lat]
        rows_per_call = max(1, ORS_MAX_ELEMENTS // n)
        url = ORS_URL.format(profile=ORS_PROFILES[mode])
        mins: list[list[float]] = []
        fallback = 0
        for start in range(0, n, rows_per_call):
            sources = list(range(start, min(n, start + rows_per_call)))
            if start:
                time.sleep(pause)  # the free plan allows 40 matrix requests per minute
            progress(f"rows {sources[0]}-{sources[-1]} of {n}")
            body = {"locations": locations, "sources": sources, "metrics": ["duration"]}
            durations = post(url, body, key)["durations"]
            for i, row in zip(sources, durations):
                out = []
                for j, sec in enumerate(row):
                    if i == j:
                        out.append(0.0)
                    elif sec is None:
                        fallback += 1
                        out.append(round(straight_line_minutes(places[i][1:], places[j][1:], mode), 2))
                    else:
                        out.append(round(sec / 60 + ORS_LEG_OVERHEAD[mode], 2))
                mins.append(out)
        return cls([p[0] for p in places], mins, mode=mode, source="openrouteservice", fallback_cells=fallback)

    # ------------------------------------------------------------ files

    def save(self, path: Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"mode": self.mode, "source": self.source, "fallback_cells": self.fallback_cells,
                                    "ids": self.ids, "minutes": self.minutes}), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "TravelMatrix":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(d["ids"], d["minutes"], mode=d["mode"], source=d["source"], fallback_cells=d.get("fallback_cells", 0))


def _ors_post(url: str, body: dict, key: str) -> dict:
    """POST one matrix request. If the new host refuses the request (403, 404 or 410), retry on the legacy host."""
    import urllib.error

    from .http import user_agent  # local import keeps this module free of HTTP setup at import time

    urls = [url]
    profile = url.rstrip("/").rsplit("/", 1)[-1]
    if url == ORS_URL.format(profile=profile):
        urls.append(ORS_LEGACY_URL.format(profile=profile))
    last_error: Exception | None = None
    for u in urls:
        req = urllib.request.Request(
            u, data=json.dumps(body).encode("utf-8"), method="POST",
            headers={"Authorization": key, "Content-Type": "application/json", "User-Agent": user_agent()},
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last_error = e
            if e.code not in (403, 404, 410):
                raise
    raise RuntimeError(f"openrouteservice refused the request on every host: {last_error}. "
                       "Check that ORS_API_KEY is the key from your dashboard.")
