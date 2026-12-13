"""The loaded attractions of one city, and turning a user's choices into a planning Problem.

    cat = Catalog.load(Path("data"), "Chicago")
    problem = cat.problem(start_id, weights={"museums": 5, "parks_nature": 3}, budget=480, k=10)
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Collection, Mapping, Optional

from .hours import WeeklyHours, parse_hours, windows_on
from .interests import UNPLANNABLE, categorize, interest_score, visit_minutes
from .models import Attraction
from .planner import Candidate, Problem, Windows, visit_start
from .travel import TravelMatrix, haversine_km

DEFAULT_K = 12
# A listing is a coordinate typo when it lies farther from the city's median point than
# FAR_FACTOR x the 95th-percentile distance (never less than FAR_FLOOR_KM). Relative, so a large
# city keeps its outlying sights; Chicago: p95 15 km -> limit 77 km, nearest real outlier 25 km,
# the typo 4,438 km.
FAR_FACTOR = 5
FAR_FLOOR_KM = 30
# A second, finer check: a listing far from the rest of its own district (Wikivoyage groups listings by
# neighbourhood) is misplaced, e.g. Graceland Cemetery placed in Lake Michigan, 13.7 km from the rest of
# Uptown. Misplaced = more than DISTRICT_FACTOR x the district's 75th-percentile distance from its median
# point AND more than DISTRICT_MIN_KM. Only districts with at least DISTRICT_MIN_SIZE located listings.
DISTRICT_FACTOR = 8
DISTRICT_MIN_KM = 5
DISTRICT_MIN_SIZE = 4
SELECTIONS = ("nearest", "value_rate")


def city_slug(city: str) -> str:
    return city.lower().replace(" ", "_")


def attractions_path(data_dir: Path, city: str) -> Path:
    return Path(data_dir) / f"attractions_{city_slug(city)}.jsonl"


TRAVEL_MODES = ("walking", "driving", "walk_ride", "transit")
_SUFFIX = {"openrouteservice": "ors", "straight-line": "straight", "CTA timetable": "gtfs"}


def matrix_path(data_dir: Path, city: str, mode: str, source: str) -> Path:
    return Path(data_dir) / f"matrix_{city_slug(city)}_{mode}_{_SUFFIX[source]}.json"


@dataclass
class Catalog:
    """All attractions of a city plus what the planner needs about them.

    Invariants: attraction keys are unique; every key in `matrix` belongs to a
    plannable attraction (has coordinates, at least one category, and is not
    an event).
    """

    city: str
    attractions: list[Attraction]
    categories: dict[str, frozenset[str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        keys = [a.key for a in self.attractions]
        if len(set(keys)) != len(keys):
            raise ValueError("attraction keys must be unique")
        self.by_key = {a.key: a for a in self.attractions}
        if not self.categories:
            self.categories = {a.key: categorize(a) for a in self.attractions}
        self._hours: dict[str, Optional[WeeklyHours]] = {}
        located = [a for a in self.attractions if a.has_coords]
        self.far: set[str] = set()
        if located:
            center = (_median([a.lat for a in located]), _median([a.lon for a in located]))
            dist = {a.key: haversine_km(center, (a.lat, a.lon)) for a in located}
            self.far_limit_km = far_limit_km(list(dist.values()))
            self.far = {k for k, d in dist.items() if d > self.far_limit_km}
            self.far |= district_outliers([a for a in located if a.key not in self.far])

    def on_map(self, a: Attraction) -> bool:
        """Has coordinates that are plausibly right: not far outside the city (Wikivoyage sometimes drops a digit,
        e.g. lat 1.96 for 41.96) and not far from the rest of its own district."""
        return a.has_coords and a.key not in self.far

    @classmethod
    def load(cls, data_dir: Path, city: str) -> "Catalog":
        path = attractions_path(data_dir, city)
        with path.open(encoding="utf-8") as f:
            attractions = [Attraction.from_dict(json.loads(line)) for line in f if line.strip()]
        return cls(city, attractions)

    def plannable(self) -> list[Attraction]:
        """Attractions the planner can use: plausible coordinates, at least one category, not an event."""
        return [a for a in self.attractions
                if self.on_map(a) and self.categories[a.key] and not (self.categories[a.key] & UNPLANNABLE)]

    def places(self) -> list[tuple[str, float, float]]:
        return [(a.key, a.lat, a.lon) for a in self.plannable()]

    def load_matrix(self, data_dir: Path, mode: str = "walking") -> TravelMatrix:
        """Travel times for a mode.

        walking / driving: the openrouteservice matrix if it was built, else a straight-line one.
        walk_ride: each leg walks or rides (taxi/rideshare), whichever is quicker.
        transit: the matrix built from the transit timetable (build_transit_matrix.py), which already
        walks when walking is quicker; walking alone when it has not been built."""
        if mode not in TRAVEL_MODES:
            raise ValueError(f"mode must be one of {TRAVEL_MODES}")
        if mode == "walk_ride":
            walk, ride = self.load_matrix(data_dir, "walking"), self.load_matrix(data_dir, "driving")
            return TravelMatrix.fastest([walk, ride], "walk_ride", f"{walk.source} (walk or ride)")
        if mode == "transit":
            path = matrix_path(data_dir, self.city, "transit", "CTA timetable")
            return TravelMatrix.load(path) if path.exists() else self.load_matrix(data_dir, "walking")
        ors = matrix_path(data_dir, self.city, mode, "openrouteservice")
        if ors.exists():
            return TravelMatrix.load(ors)
        return TravelMatrix.from_straight_line(self.places(), mode)

    def hours(self, key: str) -> Optional[WeeklyHours]:
        """Parsed weekly opening hours, or None when unknown (no text, or text the parser cannot read)."""
        if key not in self._hours:
            self._hours[key] = parse_hours(self.by_key[key].hours)
        return self._hours[key]

    def windows(self, key: str, weekday: Optional[int], start_minute: int) -> Windows:
        """Opening windows on `weekday` in planner time (minutes after `start_minute`, the day's start clock).

        None = no constraint (no weekday chosen, or hours unknown); () = closed for the rest of that day.
        """
        if weekday is None:
            return None
        w = windows_on(self.hours(key), weekday)
        if w is None:
            return None
        return tuple((o - start_minute, c - start_minute) for o, c in w if c - start_minute > 0)

    def candidate(self, key: str, weights: Mapping[str, float], visit_overrides=None,
                  weekday: Optional[int] = None, start_minute: int = 9 * 60,
                  place_minutes: Optional[Mapping[str, float]] = None,
                  place_weights: Optional[Mapping[str, float]] = None) -> Candidate:
        """One attraction as a planner Candidate. Value = interest weight x hours spent there, so a 2-hour
        museum rated 5 is worth 10 and a 30-minute facade rated 3 is worth 1.5.

        Weight: the user's own score for this place (place_weights) if set, else the highest weight among its
        categories. Visit minutes: the user's own time for this place (place_minutes) if set, else the category
        default (visit_overrides per category, else DEFAULT_VISIT_MINUTES)."""
        a = self.by_key[key]
        cats = self.categories[key]
        visit = (place_minutes or {}).get(key) or visit_minutes(cats, visit_overrides)
        weight = (place_weights or {}).get(key)
        value = round((interest_score(cats, weights) if weight is None else weight) * visit / 60, 6)
        return Candidate(key, a.name, value, visit, self.windows(key, weekday, start_minute))

    def problem(
        self,
        start: str,
        weights: Mapping[str, float],
        budget: float,
        matrix: TravelMatrix,
        k: Optional[int] = DEFAULT_K,
        visit_overrides: Optional[Mapping[str, int]] = None,
        weekday: Optional[int] = None,
        start_minute: int = 9 * 60,
        include_start: bool = False,
        selection: str = "nearest",
        place_minutes: Optional[Mapping[str, float]] = None,
        place_weights: Optional[Mapping[str, float]] = None,
        must_see: Collection[str] = (),
    ) -> Problem:
        """Build a Problem from a user's choices.

        Keep the plannable attractions with value > 0 that, on their own, can be reached, wait for (if
        closed on arrival) and visited within the budget and their opening hours on `weekday`. Of those keep k:
        - selection="nearest": the k closest to the start (ties: higher value first). Keeps the day local
          and leaves the planner a real trade-off between value and the time it costs to get there.
        - selection="value_rate": the k with the most value per minute of (travel from the start + visit),
          so a loved place farther away can still be considered.
        include_start=True makes the start the first stop (raises StartNotVisitable if it is closed or too long).

        place_weights: the user's own score for single places, replacing their category weight. Such places are
        always candidates (on top of the k) when they can be visited on their own and are worth anything.
        must_see: places the user does not want to miss. Each one that can be reached and visited on its own is
        always a candidate (on top of the k), with a bonus that makes the planner fit in as many of them as
        possible before it weighs anything else (Problem.must). A must-see start is visited first.
        """
        if selection not in SELECTIONS:
            raise ValueError(f"selection must be one of {SELECTIONS}")
        must_set = set(must_see)
        picked = must_set | set(place_weights or {})  # places the user named: always considered
        include_start = include_start or start in must_set
        pool, must_pool = [], []
        for a in self.plannable():
            if a.key == start or a.key not in matrix:
                continue
            c = self.candidate(a.key, weights, visit_overrides, weekday, start_minute, place_minutes, place_weights)
            if c.score <= 0 and a.key not in must_set:
                continue
            reach = matrix.get(start, a.key)
            begin = visit_start(c, reach)
            if begin is None or begin + c.visit > budget:
                continue
            rate = c.score / (reach + c.visit)
            (must_pool if a.key in picked else pool).append((reach, rate, c))
        if selection == "nearest":
            pool.sort(key=lambda t: (t[0], -t[2].score, t[2].id))
        else:
            pool.sort(key=lambda t: (-t[1], t[0], t[2].id))
        chosen = [c for _, _, c in must_pool] + [c for _, _, c in (pool if k is None else pool[:k])]
        start_visit = (self.candidate(start, weights, visit_overrides, weekday, start_minute, place_minutes,
                                      place_weights) if include_start else None)
        must = frozenset(c.id for c in chosen if c.id in must_set) | ({start} & must_set)
        if not must:
            return Problem(start, tuple(chosen), matrix, budget, start_visit)
        bonus = 1.0 + sum(c.score for c in chosen) + (start_visit.score if start_visit else 0.0)
        boosted = tuple(replace(c, score=round(c.score + bonus, 6)) if c.id in must else c for c in chosen)
        if start_visit is not None and start in must:
            start_visit = replace(start_visit, score=round(start_visit.score + bonus, 6))
        return Problem(start, boosted, matrix, budget, start_visit, must=must, bonus=bonus)

    def why_not_visitable(self, key: str, start: str, budget: float, matrix: TravelMatrix, weekday: Optional[int],
                          start_minute: int, visit: float) -> Optional[str]:
        """Why a place cannot be in any itinerary on its own (closed, too far, too long), or None if it can."""
        if key not in matrix or start not in matrix:
            return "it has no travel times"
        windows = self.windows(key, weekday, start_minute)
        if windows == ():
            return "it is closed that day (or for the rest of it)"
        reach = 0.0 if key == start else matrix.get(start, key)
        if reach + visit > budget:
            return f"getting there and visiting takes {round(reach + visit)} minutes, longer than your day"
        if visit_start(Candidate(key, key, 0, visit, windows), reach) is None or (
                visit_start(Candidate(key, key, 0, visit, windows), reach) + visit > budget):
            return "it closes before a visit could finish"
        return None


def _median(xs: list[float]) -> float:
    xs = sorted(xs)
    mid = len(xs) // 2
    return xs[mid] if len(xs) % 2 else (xs[mid - 1] + xs[mid]) / 2


def far_limit_km(distances: list[float]) -> float:
    """Distance from the centre beyond which a coordinate is treated as a typo: FAR_FACTOR x the 95th
    percentile of all distances, at least FAR_FLOOR_KM. Up to 5% of listings may be outliers before the
    percentile itself moves, so a few typos cannot stretch the limit."""
    xs = sorted(distances)
    p95 = xs[min(len(xs) - 1, int(0.95 * len(xs)))]
    return max(FAR_FLOOR_KM, FAR_FACTOR * p95)


def district_outliers(located: list[Attraction]) -> set[str]:
    """Keys of listings far from the rest of their own district (see DISTRICT_FACTOR)."""
    by_district: dict[str, list[Attraction]] = {}
    for a in located:
        by_district.setdefault(a.district, []).append(a)
    out = set()
    for group in by_district.values():
        if len(group) < DISTRICT_MIN_SIZE:
            continue
        mid = (_median([a.lat for a in group]), _median([a.lon for a in group]))
        dist = {a.key: haversine_km(mid, (a.lat, a.lon)) for a in group}
        xs = sorted(dist.values())
        p75 = max(xs[int(0.75 * len(xs)) - 1], 0.5)
        out |= {k for k, d in dist.items() if d > DISTRICT_MIN_KM and d > DISTRICT_FACTOR * p75}
    return out
