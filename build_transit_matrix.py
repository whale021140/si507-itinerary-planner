"""Build public-transit travel times between all plannable attractions (Chicago: CTA).

    python build_transit_matrix.py                      # downloads the CTA timetable (about 50 MB)
    python build_transit_matrix.py --gtfs path/to/google_transit.zip

Reads the CTA's published GTFS timetable, builds a simplified transit network for a
typical weekday between 10:00 and 16:00 (itinerary/transit.py), and runs Dijkstra from
every attraction. Each pair gets transit (walk, wait, ride, walk) when it beats the walking
matrix by at least MIN_SAVING minutes, else walking: nobody waits for a bus to save a minute. The result is saved to
data/matrix_<city>_transit_gtfs.json and committed, so the app needs no download.

Data provided by Chicago Transit Authority (https://www.transitchicago.com/developers/).
No key is needed. The timetable zip is kept in data/cache/ (not committed).
"""

from __future__ import annotations

import argparse
import sys
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from itinerary.catalog import Catalog, matrix_path
from itinerary.http import user_agent
from itinerary.transit import network_from_gtfs
from itinerary.travel import TravelMatrix

MIN_SAVING = 5  # minutes: take transit only when it beats walking by at least this much
CTA_GTFS_URL = "https://www.transitchicago.com/downloads/sch_data/google_transit.zip"


def next_wednesday(today: date) -> date:
    """A typical weekday inside the timetable's validity (the feed covers the coming weeks)."""
    return today + timedelta(days=(2 - today.weekday()) % 7 or 7)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--city", default="Chicago")
    p.add_argument("--gtfs", help="path to a GTFS zip; downloaded from the CTA if omitted")
    p.add_argument("--day", help="weekday to use, YYYY-MM-DD (default: next Wednesday)")
    p.add_argument("--data-dir", default="data")
    args = p.parse_args(argv)

    data = Path(args.data_dir)
    gtfs = Path(args.gtfs) if args.gtfs else data / "cache" / "cta_google_transit.zip"
    if not gtfs.exists():
        gtfs.parent.mkdir(parents=True, exist_ok=True)
        print(f"Downloading {CTA_GTFS_URL} ...", flush=True)
        req = urllib.request.Request(CTA_GTFS_URL, headers={"User-Agent": user_agent()})
        with urllib.request.urlopen(req, timeout=300) as r:
            gtfs.write_bytes(r.read())
    day = date.fromisoformat(args.day) if args.day else next_wednesday(date.today())

    cat = Catalog.load(data, args.city)
    walk = cat.load_matrix(data, "walking")
    places = [(pid, lat, lon) for pid, lat, lon in cat.places() if pid in walk]
    print(f"Building the network for {day} ...", flush=True)
    net = network_from_gtfs(gtfs, day)
    print(f"  {len(net.adj):,} nodes, {sum(len(a) for a in net.adj):,} edges; Dijkstra from {len(places)} places",
          flush=True)
    times = net.times_between(places, progress=lambda i, n: print(f"  {i}/{n}", flush=True) if i % 50 == 0 else None)

    ids = [pid for pid, _, _ in places]
    no_route = 0
    mins = []
    for i, a in enumerate(ids):
        row = []
        for j, b in enumerate(ids):
            t = times[i][j]
            no_route += t is None and i != j
            w = walk.get(a, b)
            row.append(round(t if t is not None and t < w - MIN_SAVING else w, 2))
        mins.append(row)
    m = TravelMatrix(ids, mins, mode="transit", source="CTA timetable", fallback_cells=no_route)
    out = matrix_path(data, args.city, "transit", m.source)
    m.save(out)
    used = sum(mins[i][j] < walk.get(a, b) - 1e-9 for i, a in enumerate(ids) for j, b in enumerate(ids))
    print(f"{len(ids)} places; transit beats walking on {used} of {len(ids) * (len(ids) - 1)} pairs; "
          f"{no_route} pairs have no stop within reach and walk")
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
