import pytest

from itinerary.models import Attraction, normalize_name, parse_coord


def make(**kw):
    base = dict(name="Art Institute of Chicago", kind="see", district="Loop", lat=41.88, lon=-87.62)
    base.update(kw)
    return Attraction(**base)


@pytest.mark.parametrize("text,expected", [
    ("41.879444", 41.879444), (" -87.62 ", -87.62), ("", None), ("abc", None),
    ("91", None), ("-90", -90.0), ("nan", None), (None, None),
])
def test_parse_latitude(text, expected):
    assert parse_coord(text, -90, 90) == expected


def test_normalize_name_ignores_case_accents_punctuation_and_leading_the():
    assert normalize_name("The Art Institute of Chicago") == normalize_name("art institute of chicago!")
    assert normalize_name("Café Mozart") == "cafe mozart"
    assert normalize_name("Navy Pier") != normalize_name("Navy Pier Park")


def test_valid_attraction_and_round_trip():
    a = make(wikidata="Q239303", types=("art museum",))
    assert a.has_coords and a.key == "Q239303"
    assert Attraction.from_dict(a.to_dict()) == a


def test_key_falls_back_to_name():
    assert make().key == "name:art institute of chicago"


@pytest.mark.parametrize("bad", [
    dict(name="  "),
    dict(kind="eat"),
    dict(lat=None),                 # lon set, lat missing
    dict(lat=95.0),
    dict(lon=-200.0),
    dict(wikidata="239303"),
])
def test_invariants_rejected(bad):
    with pytest.raises(ValueError):
        make(**bad)


def test_no_coordinates_is_allowed():
    a = make(lat=None, lon=None)
    assert not a.has_coords
