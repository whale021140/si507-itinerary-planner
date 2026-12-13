import json
from collections import Counter
from pathlib import Path

from itinerary.models import Attraction
from itinerary.wikivoyage import deduplicate, district_titles, parse_listings

FIX = Path(__file__).parent / "fixtures"


def loop():
    return parse_listings((FIX / "loop_see_do.wikitext").read_text(), district="Loop")


# ---------------------------------------------------------------- real page (Chicago/Loop)

def test_real_page_counts():
    listings = loop()
    assert Counter(a.kind for a in listings) == {"see": 31, "do": 16}
    assert sum(a.has_coords for a in listings) == 40


def test_real_page_fields_of_first_listing():
    art = loop()[0]
    assert art.name == "Art Institute of Chicago"
    assert art.kind == "see" and art.district == "Loop"
    assert art.section == "Museums and galleries"
    assert (art.lat, art.lon) == (41.879444, -87.623889)
    assert art.wikidata == "Q239303"
    assert art.price.startswith("$32 adult")
    assert "Modern Wing" in art.description and "'''" not in art.description  # bold markup stripped


def test_real_page_keeps_section_order():
    sections = [a.section for a in loop()]
    assert sections.index("Museums and galleries") < sections.index("Parks and monuments")


# ---------------------------------------------------------------- parsing rules

def test_eat_sleep_and_untyped_listings_are_skipped():
    text = """==Eat==
* {{eat | name=Lou Mitchell's | lat=41.8 | long=-87.6 }}
==Do==
* {{listing | name=Some listing | type=buy }}
* {{listing | name=Kayak tour | type=do | lat=41.88 | long=-87.61 }}
* {{see | name= | lat=1 | long=1 }}
"""
    out = parse_listings(text, "X")
    assert [(a.name, a.kind, a.section) for a in out] == [("Kayak tour", "do", "Do")]


def test_bad_coordinates_become_missing_together():
    text = """* {{see | name=A | lat=41.9 | long= }}
* {{see | name=B | lat=abc | long=-87.6 }}
* {{see | name=C | lat=141.9 | long=-87.6 }}
"""
    assert [a.has_coords for a in parse_listings(text, "X")] == [False, False, False]


def test_bad_wikidata_id_is_dropped_and_lowercase_is_fixed():
    text = "* {{see | name=A | wikidata=foo }}\n* {{do | name=B | wikidata=q42 }}"
    assert [a.wikidata for a in parse_listings(text, "X")] == [None, "Q42"]


def test_links_in_name_are_reduced_to_text():
    out = parse_listings("* {{see | name=[[Millennium Park]] }}", "X")
    assert out[0].name == "Millennium Park"


# ---------------------------------------------------------------- de-duplication

def A(name, qid=None, district="D", **kw):
    return Attraction(name=name, kind="see", district=district, wikidata=qid, **kw)


def test_same_wikidata_id_merges_even_with_different_names():
    out, merged = deduplicate([A("Navy Pier", "Q1"), A("The Navy Pier", "Q1", district="E")])
    assert merged == 1 and len(out) == 1 and out[0].district == "D"


def test_same_name_without_ids_merges():
    out, merged = deduplicate([A("Navy Pier"), A("navy pier!")])
    assert merged == 1 and len(out) == 1


def test_same_name_different_ids_stays_separate():
    out, merged = deduplicate([A("Union Station", "Q1"), A("Union Station", "Q2")])
    assert merged == 0 and len(out) == 2


def test_merge_fills_missing_fields_but_never_overwrites():
    first = A("Navy Pier", hours="10-5")
    second = A("Navy Pier", "Q7", lat=41.89, lon=-87.6, hours="9-9", price="Free")
    out, _ = deduplicate([first, second])
    assert out[0].hours == "10-5"                      # kept
    assert out[0].price == "Free" and out[0].wikidata == "Q7" and out[0].has_coords  # filled


def test_id_learned_from_merge_is_used_for_later_matches():
    out, merged = deduplicate([A("Navy Pier"), A("Navy Pier", "Q7"), A("Chicago's pier", "Q7")])
    assert merged == 2 and len(out) == 1


def test_first_seen_order_is_kept():
    out, _ = deduplicate([A("B"), A("A"), A("b")])
    assert [a.name for a in out] == ["B", "A"]


# ---------------------------------------------------------------- district list

def test_district_titles_falls_back_to_city_page():
    empty = json.dumps({"query": {"allpages": []}})
    assert district_titles("Ann Arbor", lambda url: empty) == ["Ann Arbor"]


def test_district_titles_sorted():
    body = json.dumps({"query": {"allpages": [{"title": "Chicago/Loop"}, {"title": "Chicago/Hyde Park"}]}})
    assert district_titles("Chicago", lambda url: body) == ["Chicago/Hyde Park", "Chicago/Loop"]
