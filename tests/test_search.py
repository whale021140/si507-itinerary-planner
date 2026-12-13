"""Finding a place without knowing its exact name."""

from pathlib import Path

import pytest

from itinerary.catalog import Catalog
from itinerary.search import search


@pytest.fixture(scope="module")
def places():
    return Catalog.load(Path(__file__).resolve().parents[1] / "data", "Chicago").plannable()


@pytest.mark.parametrize("query, first, tier", [
    ("Navy Pier", "Navy Pier", 0),  # exact
    ("navy pier", "Navy Pier", 0),  # case does not matter
    ("art institute", "Art Institute of Chicago", 1),  # part of the name
    ("art inst", "Art Institute of Chicago", 1),
    ("shed aquarium", "John G. Shedd Aquarium", 2),  # word starts
    ("wrigly field", "Wrigley Field", 3),  # misspelt
    ("navy peir", "Navy Pier", 3),
    ("lincon park zoo", "Lincoln Park Zoo", 3),
    ("the bean", "Millennium Park", 4),  # a nickname in the description (Cloud Gate)
    ("willis", "The Skydeck", 4),  # the tower's current name, in the description
])
def test_first_match(places, query, first, tier):
    best = search(places, query)[0]
    assert (best.attraction.name, best.tier) == (first, tier)


def test_ranking_and_limits(places):
    names = [m.attraction.name for m in search(places, "cultural center", limit=10)]
    assert "Chicago Cultural Center" in names and len(names) <= 10
    tiers = [m.tier for m in search(places, "sears tower")]
    assert tiers == sorted(tiers)  # better kinds of match first
    assert search(places, "") == [] and search(places, "zzzz qqqq") == []
    assert len(search(places, "museum", limit=3)) == 3
