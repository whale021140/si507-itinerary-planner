"""Load a city's attractions from Wikivoyage and Wikidata, and print what was read.

    python load_data.py                     # Chicago, uses data/cache/
    python load_data.py --city Copenhagen
    python load_data.py --offline           # cache only

Writes one attraction per line to data/attractions_<city>.jsonl.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

from itinerary.http import CachedFetcher
from itinerary.wikidata import enrich, fetch_info
from itinerary.wikivoyage import deduplicate, district_titles, page_wikitext, parse_listings


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--city", default="Chicago")
    p.add_argument("--cache-dir", default="data/cache")
    p.add_argument("--offline", action="store_true")
    args = p.parse_args(argv)

    get = CachedFetcher(Path(args.cache_dir), offline=args.offline)
    try:
        titles = district_titles(args.city, get)
        raw = []
        for title in titles:
            raw.extend(parse_listings(page_wikitext(title, get), district=title.split("/", 1)[-1]))
        unique, merged = deduplicate(raw)
        info = fetch_info((a.wikidata for a in unique if a.wikidata), get)
    except FileNotFoundError as e:
        print(f"error: {e}\nRun once without --offline to fill the cache.", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"error: network problem: {e}", file=sys.stderr)
        return 1
    attractions = enrich(unique, info)

    out = Path("data") / f"attractions_{args.city.lower().replace(' ', '_')}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as f:
        for a in attractions:
            f.write(json.dumps(a.to_dict(), ensure_ascii=False) + "\n")

    kinds = Counter(a.kind for a in attractions)
    with_coords = sum(a.has_coords for a in attractions)
    from_wikidata = sum(1 for a, u in zip(attractions, unique) if a.has_coords and not u.has_coords)
    with_qid = sum(a.wikidata is not None for a in attractions)
    typed = sum(bool(a.types) for a in attractions)
    type_counts = Counter(t for a in attractions for t in a.types)
    districts = Counter(a.district for a in attractions)

    print(f"City: {args.city}  ({len(titles)} Wikivoyage articles)")
    print(f"Listings parsed: {len(raw)}  ->  unique attractions: {len(attractions)}  ({merged} duplicates merged)")
    print("  by kind: " + ", ".join(f"{k}={v}" for k, v in sorted(kinds.items())))
    print(f"  with coordinates: {with_coords}  ({from_wikidata} filled from Wikidata)")
    print(f"  with Wikidata id: {with_qid}  (types found for {typed})")
    print("Top Wikidata types: " + ", ".join(f"{t}={n}" for t, n in type_counts.most_common(6)))
    print("Top districts: " + ", ".join(f"{d}={n}" for d, n in districts.most_common(5)))
    print(f"HTTP requests: {get.network_calls} network, {get.cache_hits} from cache")
    print(f"Wrote {len(attractions)} attractions to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
