"""The Streamlit app starts, shows its three modes (two for travellers, one for product analysis), and plans without
errors (no browser needed)."""

from datetime import date
from pathlib import Path

from streamlit.testing.v1 import AppTest

APP = str(Path(__file__).resolve().parents[1] / "app.py")


def _keys():
    from itinerary.catalog import Catalog
    return {a.name: a.key for a in Catalog.load(Path(APP).parent / "data", "Chicago").plannable()}


KEY = _keys()


def test_app_runs_all_three_modes():
    at = AppTest.from_file(APP, default_timeout=120).run()
    assert not at.exception
    assert [t.label for t in at.tabs] == ["Plan a day", "Explore attractions"]
    metrics = {m.label: m.value for m in at.metric}
    assert int(metrics["Stops"]) > 0
    assert at.dataframe  # itinerary and explore tables are rendered
    at.switch_page("ui/compare.py").run()  # the product-analysis page, separate from the travellers' one
    assert not at.exception
    assert any(h.value == "Compare planners" for h in at.header)
    assert set(at.dataframe[0].value["Planner"]) >= {"Greedy", "Backtracking"}


def test_compare_button_finds_a_greedy_loss():
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.switch_page("ui/compare.py").run()
    next(b for b in at.button if b.label.startswith("Find an input")).click().run()
    assert not at.exception
    assert any("Greedy loses" in e.value for e in at.error) or at.info


def test_no_interests_shows_a_warning():
    at = AppTest.from_file(APP, default_timeout=120).run()
    for s in at.sidebar.slider:
        if s.key and s.key.startswith("w_"):
            s.set_value(0)
    at.run()
    assert not at.exception
    assert any("No attraction matches" in w.value for w in at.warning)


def pick(at, *names):
    next(m for m in at.multiselect if m.label.startswith("Or pick")).set_value(list(names)).run()


def test_weekday_start_stop_and_selection_options():
    at = AppTest.from_file(APP, default_timeout=120).run()
    table = at.dataframe[0].value
    assert {"Wait (min)", "Hours that day"} <= set(table.columns)
    assert any(m.value.startswith("**Starting at Millennium Park.**") for m in at.markdown)
    pick(at, "Millennium Park")  # the default start, now a must-see: visited first
    at.sidebar.date_input[0].set_value(date(2026, 12, 14))  # a Monday
    at.sidebar.radio[1].set_value("The most worthwhile, even if farther away")
    at.run()
    assert not at.exception
    first = at.dataframe[0].value.iloc[0]
    assert first["Attraction"] == "Millennium Park" and first["Arrive"] == "09:00"
    at.sidebar.checkbox[0].check().run()  # ignore opening hours
    assert not at.exception
    assert set(at.dataframe[0].value["Hours that day"]) == {"hours ignored"}


def test_start_here_moves_the_start_and_only_one_is_ticked():
    at = AppTest.from_file(APP, default_timeout=120).run()
    pick(at, "Navy Pier", "Wrigley Field")
    boxes = {b.key: b for b in at.checkbox if b.key and b.key.startswith("st_")}
    boxes["st_" + KEY["Wrigley Field"]].check().run()
    assert any(m.value.startswith("**Starting at Wrigley Field.**") for m in at.markdown)
    assert at.dataframe[0].value.iloc[0]["Attraction"] == "Wrigley Field"  # a must-see start is the first stop
    next(b for b in at.checkbox if b.key == "st_" + KEY["Navy Pier"]).check().run()
    ticked = [b.key for b in at.checkbox if b.key and b.key.startswith("st_") and b.value]
    assert ticked == ["st_" + KEY["Navy Pier"]]
    pick(at, "Wrigley Field")  # removing the start's place goes back to the default start
    assert any(m.value.startswith("**Starting at Millennium Park.**") for m in at.markdown)


def test_closed_start_falls_back_to_plain_start():
    from itinerary.catalog import Catalog
    from itinerary.hours import windows_on
    cat = Catalog.load(Path(APP).parent / "data", "Chicago")
    closed = next(a.name for a in sorted(cat.plannable(), key=lambda a: a.name)
                  if cat.hours(a.key) and not windows_on(cat.hours(a.key), 0))
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.sidebar.date_input[0].set_value(date(2026, 12, 14))
    pick(at, closed)
    next(b for b in at.checkbox if b.key == "st_" + KEY[closed]).check().run()
    assert not at.exception
    assert any("only the starting point" in i.value for i in at.info)


def test_festivals_for_the_trip_month_are_listed_not_planned():
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.sidebar.date_input[0].set_value(date(2027, 6, 19)).run()
    assert not at.exception
    assert any("Festivals that may be on in June" in h.value for h in at.subheader)
    june = at.dataframe[1].value
    assert {"Pride Parade", "Old Town Art Fair", "Grant Park Music Festival"} <= set(june["Festival"])
    assert not set(june["Festival"]) & set(at.dataframe[0].value["Attraction"])  # not in the route
    at.sidebar.date_input[0].set_value(date(2027, 2, 6)).run()
    assert set(at.dataframe[1].value["Festival"]) == {"Doc Films"}  # the only one Wikivoyage places in winter


def test_user_can_set_one_places_visit_time():
    at = AppTest.from_file(APP, default_timeout=120).run()
    name = "Art Institute of Chicago"
    assert at.dataframe[0].value.set_index("Attraction").loc[name, "Visit (min)"] == 120  # museum default
    next(s for s in at.selectbox if s.label == "Details for").set_value(name).run()
    next(n for n in at.number_input if n.label == "Your visit time here (minutes)").set_value(180).run()
    assert not at.exception
    assert at.dataframe[0].value.set_index("Attraction").loc[name, "Visit (min)"] == 180
    assert any("Your own visit time is used for 1 place" in c.value for c in at.sidebar.caption)
    next(b for b in at.sidebar.button if b.label.startswith("Reset")).click().run()
    assert at.dataframe[0].value.set_index("Attraction").loc[name, "Visit (min)"] == 120
    assert not any("Your own visit time" in c.value for c in at.sidebar.caption)
    assert next(n for n in at.number_input if n.label == "Your visit time here (minutes)").value == 120


def test_start_and_finish_times_set_the_budget():
    from datetime import time
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.sidebar.time_input[0].set_value(time(10, 0))
    at.sidebar.time_input[1].set_value(time(13, 30)).run()
    assert not at.exception
    assert {m.label: m.value for m in at.metric}["Time used"].endswith("of 3.5 h")
    at.sidebar.time_input[1].set_value(time(9, 0)).run()  # finish before start
    assert any("finish time must be later" in e.value for e in at.sidebar.error)


def test_interest_in_half_steps_and_every_travel_mode():
    at = AppTest.from_file(APP, default_timeout=120).run()
    museums = next(s for s in at.sidebar.slider if s.key == "w_museums")
    assert museums.step == 0.5
    museums.set_value(4.5).run()
    expected = {"Walking": {"Walk"}, "Driving": {"Drive"}, "Walk + taxi": {"Walk", "Taxi"},
                "Public transit": {"Walk", "Transit"}}
    for label, allowed in expected.items():
        at.sidebar.radio[0].set_value(label).run()
        assert not at.exception, label
        assert set(at.dataframe[0].value["By"]) <= allowed, label


def test_must_see_places_by_search_and_full_list():
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.text_input[0].set_value("wrigly field").run()  # misspelt on purpose
    next(b for b in at.button if b.key == "add_" + KEY["Wrigley Field"]).click().run()
    assert not at.exception
    plan = at.dataframe[0].value.set_index("Attraction")
    assert plan.loc["Wrigley Field", "Your pick"] == "Must see"  # far away, and sports scored 0
    full = next(m for m in at.multiselect if m.label.startswith("Or pick from the full list"))
    full.set_value(["Wrigley Field", "Art Institute of Chicago"]).run()
    art = KEY["Art Institute of Chicago"]
    next(r for r in at.radio if r.key == f"mh_{art}").set_value("My own score").run()
    next(s for s in at.slider if s.key == f"ms_{art}").set_value(5.0).run()
    next(n for n in at.number_input if n.key == f"mm_{art}").set_value(60).run()
    assert not at.exception
    row = at.dataframe[0].value.set_index("Attraction").loc["Art Institute of Chicago"]
    assert (row["Your pick"], row["Visit (min)"], row["Value"]) == ("Your score 5", 60, 5.0)
    next(s for s in at.slider if s.key == f"ms_{art}").set_value(0.0).run()  # "not interested"
    assert "Art Institute of Chicago" not in set(at.dataframe[0].value["Attraction"])
    full.set_value([]).run()
    assert "Wrigley Field" not in set(at.dataframe[0].value["Attraction"])


def test_a_must_see_place_that_is_closed_is_explained():
    from itinerary.catalog import Catalog
    from itinerary.hours import windows_on
    cat = Catalog.load(Path(APP).parent / "data", "Chicago")
    closed = next(a.name for a in sorted(cat.plannable(), key=lambda a: a.name)
                  if cat.hours(a.key) and not windows_on(cat.hours(a.key), 0))
    at = AppTest.from_file(APP, default_timeout=120).run()
    at.sidebar.date_input[0].set_value(date(2026, 12, 14))  # a Monday
    next(m for m in at.multiselect if m.label.startswith("Or pick")).set_value([closed]).run()
    assert not at.exception
    assert any(closed in w.value and "closed" in w.value for w in at.warning)
