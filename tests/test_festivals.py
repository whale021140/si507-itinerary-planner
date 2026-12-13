"""Festival months read from Wikivoyage text."""

from pathlib import Path

import pytest

from itinerary.catalog import Catalog
from itinerary.festivals import festival_months, months_in
from itinerary.interests import UNPLANNABLE


@pytest.mark.parametrize("text, months", [
    ("Last weekend of June", {6}),
    ("late July or early August", {7, 8}),
    ("plays about three times per week June–August", {6, 7, 8}),
    ("Nov-Feb on weekends", {11, 12, 1, 2}),  # wraps the year
    ("One weekend in May: Fri-Sun noon-10PM", {5}),
    ("Mole de Mayo", set()),  # Spanish, not the month
    ("May be crowded on weekends", set()),  # the verb
    ("St Patrick's Day is a huge affair", {3}),
    ("watch Independence Day fireworks", {7}),
    ("Labor Day weekend", {9}),
    ("nightly during the school year and Wed-Sat during the summer", set(range(1, 13))),
    ("11AM-9PM", set()),
    ("", set()),
])
def test_months_in(text, months):
    assert months_in(text) == months


def test_real_festivals():
    cat = Catalog.load(Path(__file__).resolve().parents[1] / "data", "Chicago")
    found = {a.name: festival_months(a) for a in cat.attractions if cat.categories[a.key] & UNPLANNABLE}
    assert len(found) == 16
    assert found["Pride Parade"] == {6}
    assert found["Fiesta del Sol"] == {7, 8}
    assert found["Air & Water Show"] == {8}  # from the description: "Every August"
    assert found["Saint Patrick's Day Parade"] == {3}
    assert found["Lollapalooza"] is None  # Wikivoyage gives no month: say so, don't guess
    assert sum(m is None for m in found.values()) == 5
