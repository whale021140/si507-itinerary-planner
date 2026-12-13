"""Build the travel-time matrix between all plannable attractions of a city.

    python build_matrix.py                    # walking, openrouteservice if ORS_API_KEY is set
    python build_matrix.py --mode driving
    python build_matrix.py --straight-line    # no key, no network: great-circle estimate

The openrouteservice result is saved to data/matrix_<city>_<mode>_ors.json and
is what the app and experiments use when present. Without it they fall back to
a straight-line matrix computed on the fly, so this step is optional.

Get a free key at https://openrouteservice.org/dev/#/signup and set it in your own
shell (never commit it):

    export ORS_API_KEY="..."
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from itinerary.catalog import Catalog, matrix_path
from itinerary.travel import TravelMatrix


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--city", default="Chicago")
    p.add_argument("--mode", choices=["walking", "driving"], default="walking")
    p.add_argument("--straight-line", action="store_true")
    p.add_argument("--data-dir", default="data")
    args = p.parse_args(argv)

    data = Path(args.data_dir)
    cat = Catalog.load(data, args.city)
    places = cat.places()
    if args.straight_line:
        m = TravelMatrix.from_straight_line(places, args.mode)
    else:
        if not os.environ.get("ORS_API_KEY"):
            print("error: set ORS_API_KEY, or pass --straight-line", file=sys.stderr)
            return 1
        m = TravelMatrix.from_openrouteservice(places, args.mode, progress=lambda s: print("  " + s, flush=True))
    out = matrix_path(data, args.city, args.mode, m.source)
    m.save(out)
    cells = len(places) * (len(places) - 1)
    print(f"{len(places)} places, {cells} pairs, source={m.source}, mode={args.mode}")
    if m.fallback_cells:
        print(f"{m.fallback_cells} pairs had no route and use the straight-line estimate")
    print(f"Wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
