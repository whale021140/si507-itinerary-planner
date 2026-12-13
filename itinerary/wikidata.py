"""Add types ("instance of") and missing coordinates from Wikidata.

One SPARQL query per batch of ids:

    SELECT ?item ?typeLabel ?coord WHERE {
      VALUES ?item { wd:Q239303 ... }
      OPTIONAL { ?item wdt:P31 ?type . ?type rdfs:label ?typeLabel . FILTER(LANG(?typeLabel) = "en") }
      OPTIONAL { ?item wdt:P625 ?coord }
    }
"""

from __future__ import annotations

import json
import re
import urllib.parse
from dataclasses import dataclass
from typing import Iterable, Optional

from .http import Fetcher
from .models import Attraction

ENDPOINT = "https://query.wikidata.org/sparql"
BATCH = 50

_POINT = re.compile(r"Point\(\s*(-?[\d.]+)\s+(-?[\d.]+)\s*\)")


@dataclass(frozen=True)
class EntityInfo:
    types: tuple[str, ...] = ()
    coord: Optional[tuple[float, float]] = None  # (lat, lon)


def sparql_url(qids: list[str]) -> str:
    values = " ".join(f"wd:{q}" for q in qids)
    query = (
        "SELECT ?item ?typeLabel ?coord WHERE { "
        f"VALUES ?item {{ {values} }} "
        "OPTIONAL { ?item wdt:P31 ?type . ?type rdfs:label ?typeLabel . FILTER(LANG(?typeLabel) = \"en\") } "
        "OPTIONAL { ?item wdt:P625 ?coord } }"
    )
    return ENDPOINT + "?" + urllib.parse.urlencode({"query": query, "format": "json"})


def parse_point(literal: str) -> Optional[tuple[float, float]]:
    """WKT 'Point(lon lat)' -> (lat, lon), or None if malformed or out of range."""
    m = _POINT.search(literal or "")
    if not m:
        return None
    lon, lat = float(m.group(1)), float(m.group(2))
    if not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    return lat, lon


def parse_sparql(body: str) -> dict[str, EntityInfo]:
    rows = json.loads(body)["results"]["bindings"]
    types: dict[str, set[str]] = {}
    coords: dict[str, tuple[float, float]] = {}
    for row in rows:
        qid = row["item"]["value"].rsplit("/", 1)[-1]
        types.setdefault(qid, set())
        if "typeLabel" in row:
            types[qid].add(row["typeLabel"]["value"])
        if "coord" in row and qid not in coords:
            pt = parse_point(row["coord"]["value"])
            if pt:
                coords[qid] = pt
    return {q: EntityInfo(tuple(sorted(t)), coords.get(q)) for q, t in types.items()}


def fetch_info(qids: Iterable[str], get: Fetcher, batch: int = BATCH) -> dict[str, EntityInfo]:
    ids = sorted(set(qids))
    out: dict[str, EntityInfo] = {}
    for i in range(0, len(ids), batch):
        out.update(parse_sparql(get(sparql_url(ids[i:i + batch]))))
    return out


def enrich(attractions: list[Attraction], info: dict[str, EntityInfo]) -> list[Attraction]:
    """Attach Wikidata types; fill coordinates only where Wikivoyage had none."""
    result = []
    for a in attractions:
        e = info.get(a.wikidata) if a.wikidata else None
        if e is None:
            result.append(a)
            continue
        changes = {"types": e.types}
        if not a.has_coords and e.coord:
            changes.update(lat=e.coord[0], lon=e.coord[1])
        result.append(a.with_updates(**changes))
    return result
