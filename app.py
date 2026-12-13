"""Streamlit interface: three ways to explore the Chicago attractions.

    streamlit run app.py

1. Plan a day: choose interests, a start and a time budget; the exact planner
   (backtracking) returns the best itinerary, shown on a map with arrival times.
2. Explore: search and filter all attractions, with a detail view.
3. Compare planners: greedy vs backtracking on the same input, with score,
   time used, running time and search size.

Runs offline: it reads data/ and needs no API key.
"""

from __future__ import annotations

import html
import math
import random
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd
import pydeck as pdk
import streamlit as st

from itinerary.catalog import DEFAULT_K, Catalog
from itinerary.festivals import MONTH_NAMES, festival_months
from itinerary.hours import DAY_NAMES, describe
from itinerary.interests import CATEGORIES, DEFAULT_VISIT_MINUTES, LABELS, UNPLANNABLE, visit_minutes
from itinerary.search import search
from itinerary.planner import (BRUTE_FORCE_LIMIT, Itinerary, SearchStats, StartNotVisitable, backtracking, brute_force,
                               greedy)

DATA = Path(__file__).resolve().parent / "data"
CITY = "Chicago"
PLAN_CATEGORIES = [c for c in CATEGORIES if c not in UNPLANNABLE]
DEFAULT_WEIGHTS = {"museums": 5, "art": 4, "architecture": 3, "parks_nature": 3, "history": 2}

st.set_page_config(page_title="Interest-aware itinerary planner", page_icon="🗺️", layout="wide")


# ---------------------------------------------------------------- data (cached across reruns)

@st.cache_resource
def load_catalog() -> Catalog:
    return Catalog.load(DATA, CITY)


@st.cache_resource
def load_matrix(mode: str):
    return load_catalog().load_matrix(DATA, mode)


cat = load_catalog()
plannable = sorted(cat.plannable(), key=lambda a: a.name)
names = [a.name for a in plannable]
key_of = {a.name: a.key for a in plannable}
plannable_keys = set(key_of.values())


# ---------------------------------------------------------------- sidebar: shared planning inputs

st.sidebar.header("Your day")
st.sidebar.subheader("When")
t1, t2 = st.sidebar.columns(2)
start_clock = t1.time_input("Start", value=datetime.strptime("09:00", "%H:%M").time(), step=timedelta(minutes=30))
end_clock = t2.time_input("Finish by", value=datetime.strptime("17:00", "%H:%M").time(), step=timedelta(minutes=30))
budget = (end_clock.hour * 60 + end_clock.minute) - (start_clock.hour * 60 + start_clock.minute)
if budget <= 0:
    st.sidebar.error("The finish time must be later than the start time (the day cannot run past midnight).")
    st.stop()
hours = budget / 60
trip_date = st.sidebar.date_input("Date", value=date.today(), format="YYYY-MM-DD",
                                  help="Sets the day of the week for opening hours and the month for festivals.")
ignore_hours = st.sidebar.checkbox("Ignore opening hours", value=False,
                                   help="By default, places closed that day are left out; the plan waits for a place "
                                        "to open and finishes each visit before it closes. Places whose hours could "
                                        "not be read are treated as open.")
day_choice = DAY_NAMES[trip_date.weekday()]
weekday = None if ignore_hours else trip_date.weekday()
include_start = False  # the start is visited first only when it is a must-see place (see picks_panel)
TRAVEL_MODES = {"Walking": "walking", "Driving": "driving", "Walk + taxi": "walk_ride",
                "Public transit": "transit"}
st.sidebar.subheader("Getting around")
mode = TRAVEL_MODES[st.sidebar.radio(
    "Getting around", list(TRAVEL_MODES), label_visibility="collapsed",
    help="Walk + taxi: each leg walks or takes a taxi/rideshare, whichever is quicker. Public transit: CTA buses and "
         "'L' trains, walking when that is quicker; travel times use typical weekday daytime service.")]
st.sidebar.subheader("What you enjoy")
st.sidebar.caption("0 = skip, 5 = love it. A stop is worth your score for its kind of place, times the hours you "
                   "spend there.")
weights = {c: st.sidebar.slider(LABELS[c], 0.0, 5.0, float(DEFAULT_WEIGHTS.get(c, 0)), 0.5, key=f"w_{c}",
                                format="%.1f")
           for c in PLAN_CATEGORIES}
with st.sidebar.expander("More options"):
    k = st.slider("How many places to choose from", 4, 18, DEFAULT_K,
                  help="The planner picks your best route among this many places that match your interests. More "
                       "places can give a better day, but planning takes longer.")
    selection_label = st.radio(
        "Which places to choose from",
        ["The closest to where I start", "The most worthwhile, even if farther away"],
        help="Closest keeps the day in one area. Most worthwhile weighs each place's value against the time it "
             "takes to get there, so a place you love a bit farther away can make the list.")
    selection = "nearest" if selection_label.startswith("The closest") else "value_rate"
    st.markdown("**How long you usually spend at each kind of place**")
    visit_overrides = {c: st.number_input(f"{LABELS[c]} (minutes)", 10, 300, DEFAULT_VISIT_MINUTES[c], 5,
                                          key=f"v_{c}") for c in PLAN_CATEGORIES}
    # Per-place visit times the user set in the Explore tab; they win over the category minutes above.
    place_minutes: dict[str, int] = st.session_state.setdefault("place_minutes", {})
    if place_minutes:
        st.caption(f"Your own visit time is used for {len(place_minutes)} place(s): "
                   + ", ".join(f"{cat.by_key[k_].name} {m} min" for k_, m in sorted(place_minutes.items(),
                               key=lambda km: cat.by_key[km[0]].name)))
        def _reset_place_minutes():
            for key in list(place_minutes):
                for prefix in MINUTE_WIDGETS:
                    st.session_state.pop(f"{prefix}{key}", None)  # so the boxes show the default again
            place_minutes.clear()

        st.button("Reset them to the category minutes", on_click=_reset_place_minutes)

matrix = load_matrix(mode)
# The start is chosen with "Start here" in the list of places you don't want to miss; until then, a central default.
DEFAULT_START = key_of.get("Millennium Park", plannable[0].key)
if st.session_state.get("start_key") not in plannable_keys:
    st.session_state["start_key"] = DEFAULT_START
start_key = st.session_state["start_key"]
start_name = cat.by_key[start_key].name
start_minute = start_clock.hour * 60 + start_clock.minute


MINUTE_WIDGETS = ("pm_", "mm_")  # the Explore box and the must-see list both edit place_minutes


def set_place_minutes(key: str, default: int, prefix: str) -> None:
    """Callback: store the visit time typed in one box (prefix) and reset the other box to show it."""
    value = st.session_state[f"{prefix}{key}"]
    if value == default:
        place_minutes.pop(key, None)
    else:
        place_minutes[key] = value
    for other in MINUTE_WIDGETS:
        if other != prefix:
            st.session_state.pop(f"{other}{key}", None)


# Places the user named in "Places you don't want to miss": key -> {"how": "must" | "score", "score": float}.
# Kept in session state (not only in widgets) so they survive switching pages.
picks: dict[str, dict] = st.session_state.setdefault("picks", {})


def make_problem(w=None, with_start=None, personal=True, start_only=False):
    """The planning problem for the sidebar inputs. personal=False leaves out the user's must-see places and
    own scores (the product-analysis comparison uses the plain interest model)."""
    with_start = include_start if with_start is None else with_start
    must = [k_ for k_, v in picks.items() if v["how"] == "must" and not (start_only and k_ == start_key)] \
        if personal else []
    own = {k_: v["score"] for k_, v in picks.items() if v["how"] == "score"} if personal else {}
    return cat.problem(start_key, w or weights, budget, matrix, k=k, visit_overrides=visit_overrides,
                       place_minutes=place_minutes, must_see=must, place_weights=own,
                       weekday=weekday, start_minute=start_minute, include_start=with_start, selection=selection)


def safe_problem(w=None, personal=True):
    """make_problem, falling back to not visiting the start when it is closed or too long for the day."""
    try:
        return make_problem(w, personal=personal), None
    except StartNotVisitable:
        return make_problem(w, with_start=False, personal=personal, start_only=True), (
            f"{start_name} can't be visited at the start of the day ({hours_text(start_key)} on {day_choice}), "
            "so it is only the starting point.")


def hours_text(key: str) -> str:
    if weekday is None:
        return "hours ignored"
    h = cat.hours(key)
    return "unknown" if h is None else describe(h, weekday)


def clock(minutes: float) -> str:
    base = datetime.combine(datetime.today(), start_clock)
    return (base + timedelta(minutes=minutes)).strftime("%H:%M")


def leg_by(a: str, b: str) -> str:
    """How a leg is travelled. Mixed modes take whichever is quicker, so compare with walking."""
    if a == b:
        return "-"
    if mode in ("walking", "driving"):
        return {"walking": "Walk", "driving": "Drive"}[mode]
    walk = load_matrix("walking")
    if a not in walk or b not in walk or matrix.get(a, b) >= walk.get(a, b) - 1e-6:
        return "Walk"
    return "Taxi" if mode == "walk_ride" else "Transit"


def pick_label(key: str) -> str:
    v = picks.get(key)
    if not v:
        return ""
    return "Must see" if v["how"] == "must" else f"Your score {v['score']:g}"


def itinerary_table(it: Itinerary, problem) -> pd.DataFrame:
    rows, prev_leave, here = [], 0.0, start_key
    for i, s in enumerate(it.stops, 1):
        a = cat.by_key[s.id]
        rows.append({
            "#": i, "Attraction": s.name, "Arrive": clock(s.arrive), "Leave": clock(s.leave),
            "Travel (min)": round(s.arrive - prev_leave), "By": leg_by(here, s.id), "Wait (min)": round(s.wait),
            "Visit (min)": round(s.leave - s.begin), "Value": round(problem.stop_value(s), 2),
            "Your pick": pick_label(s.id),
            "Hours that day": hours_text(s.id),
            "Categories": ", ".join(LABELS[c] for c in sorted(cat.categories[s.id])), "District": a.district,
        })
        prev_leave, here = s.leave, s.id
    return pd.DataFrame(rows)


def route_layers(it: Itinerary, color, problem=None, show_candidates=True):
    start = cat.by_key[start_key]
    layers = []
    if show_candidates and problem is not None:
        cands = [cat.by_key[c.id] for c in problem.candidates]
        layers.append(pdk.Layer("ScatterplotLayer", [{"lon": a.lon, "lat": a.lat, "name": a.name} for a in cands],
                                get_position="[lon, lat]", get_radius=30, radius_min_pixels=5, get_fill_color=[150, 150, 150, 160],
                                pickable=True))
    stops = [(i, s) for i, s in enumerate(it.stops, 1) if s.id != start_key]  # the start is already marked "S"
    path = [[start.lon, start.lat]] + [[cat.by_key[s.id].lon, cat.by_key[s.id].lat] for _, s in stops]
    layers.append(pdk.Layer("PathLayer", [{"path": path}], get_path="path", get_color=color, width_min_pixels=4))
    ink = [29, 43, 58]  # the start is drawn in ink, the stops in the route colour (as in the list beside the map)
    pts = [{"lon": start.lon, "lat": start.lat, "label": "S", "name": "Start: " + start.name, "fill": ink}] + [
        {"lon": cat.by_key[s.id].lon, "lat": cat.by_key[s.id].lat, "label": str(i), "name": s.name, "fill": color}
        for i, s in stops]
    layers.append(pdk.Layer("ScatterplotLayer", pts, get_position="[lon, lat]", get_radius=40, radius_min_pixels=9,
                            get_fill_color="fill", pickable=True))
    layers.append(pdk.Layer("TextLayer", pts, get_position="[lon, lat]", get_text="label", get_size=13, get_text_anchor="'middle'", get_alignment_baseline="'center'",
                            get_color=[255, 255, 255]))
    return layers


def show_map(layers, points, width_px: int = 480):
    lats, lons = [p[0] for p in points], [p[1] for p in points]
    lat, lon = (min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2
    # Fit every point in a map about width_px across (deck.gl zoom 0 shows the world in 512 px).
    lon_span = max(max(lons) - min(lons), 1e-3)
    lat_span = max(max(lats) - min(lats), 1e-3) / math.cos(math.radians(lat))
    zoom = max(9.0, min(15.0, math.log2(width_px * 360 / (512 * max(lon_span, lat_span))) - 0.3))
    st.pydeck_chart(pdk.Deck(layers=layers, map_provider="carto", map_style="light",
                             initial_view_state=pdk.ViewState(latitude=lat, longitude=lon, zoom=zoom),
                             tooltip={"text": "{name}"}))


CSS = """
<style>
/* Chicago flag: lake blue #41B6E6, star red #C8102E; ink #1D2B3A, steel #5E6B78 */
.hero h1 { font-size: 2.6rem; line-height: 1.1; margin: 0 0 .35rem 0; letter-spacing: -0.01em; }
.hero p { color: #5E6B78; font-size: 1.05rem; margin: 0; max-width: 46rem; }
.hero .flagline { height: 6px; width: 9rem; margin: 0 0 1rem 0;
  background: linear-gradient(#41B6E6 0 2px, transparent 2px 4px, #41B6E6 4px 6px); }
.route { list-style: none; margin: .5rem 0 0 0; padding: 0; }
.route li { display: grid; grid-template-columns: 6.2rem 2rem 1fr; column-gap: .6rem; }
.route .time { text-align: right; color: #5E6B78; font-variant-numeric: tabular-nums; padding-top: .15rem; }
.route .stop .time { color: #1D2B3A; font-weight: 600; }
.route .rail { position: relative; display: flex; justify-content: center; }
.route .leg .rail::before { content: ""; position: absolute; top: 0; bottom: 0; left: calc(50% - 2px); width: 4px;
  border-radius: 2px; background: #9AA6B2; }
.route .leg.walk .rail::before { background: repeating-linear-gradient(#9AA6B2 0 6px, transparent 6px 11px); }
.route .leg.transit .rail::before { background: #41B6E6; }
.route .leg.taxi .rail::before, .route .leg.drive .rail::before { background: #1D2B3A; }
.route .node { width: 1.65rem; height: 1.65rem; border-radius: 50%; border: 3px solid #C8102E; background: #FFFFFF;
  color: #C8102E; font-weight: 700; font-size: .8rem; display: flex; align-items: center; justify-content: center;
  margin-top: .05rem; position: relative; z-index: 1; }
.route .start .node, .route .end .node { background: #1D2B3A; border-color: #1D2B3A; color: #FFFFFF; font-size: .95rem; }
.route .body { padding: .1rem 0 .9rem 0; }
.route .name { font-weight: 700; font-size: 1.05rem; }
.route .meta { color: #5E6B78; font-size: .9rem; }
.route .leg .body { color: #5E6B78; font-size: .88rem; padding: .55rem 0 .7rem 0; }
.route .tag { display: inline-block; font-size: .78rem; font-weight: 600; padding: .05rem .45rem; border-radius: 4px;
  margin-right: .3rem; border: 1px solid #C8102E; color: #C8102E; }
.route .tag.score { border-color: #41B6E6; color: #1F6F9E; }
.route .tag.warn { border-color: #B7791F; color: #8A5A13; }
</style>
"""


def leg_words(how: str, minutes: float) -> str:
    m = round(minutes)
    return {"Walk": f"{m} min on foot", "Drive": f"{m} min by car, parking included",
            "Taxi": f"{m} min by taxi, waiting included", "Transit": f"{m} min by CTA bus or train, waiting included"
            }.get(how, f"{m} min")


def route_html(it: Itinerary, problem) -> str:
    """The day drawn like an 'L' line diagram: stops as stations, legs coloured by how you travel."""
    e = html.escape
    rows = [f'<li class="stop start"><div class="time">{clock(0)}</div><div class="rail"><div class="node">S</div></div>'
            f'<div class="body"><div class="name">{e(start_name)}</div><div class="meta">Start</div></div></li>']
    prev_leave, here = 0.0, start_key
    for i, s in enumerate(it.stops, 1):
        if s.id != here:
            how = leg_by(here, s.id)
            rows.append(f'<li class="leg {how.lower()}"><div class="time"></div><div class="rail"></div>'
                        f'<div class="body">{leg_words(how, s.arrive - prev_leave)}</div></li>')
        a = cat.by_key[s.id]
        kinds = ", ".join(LABELS[c] for c in sorted(cat.categories[s.id]))
        tags = []
        if pick_label(s.id):
            tags.append(f'<span class="tag{"" if picks[s.id]["how"] == "must" else " score"}">{e(pick_label(s.id))}</span>')
        if s.wait >= 1:
            tags.append(f'<span class="tag warn">Wait {round(s.wait)} min for it to open</span>')
        hours_today = hours_text(s.id)
        opening = ("" if weekday is None else
                   "; hours unknown, check before you go" if hours_today == "unknown" else
                   f"; open {hours_today} today")
        rows.append(f'<li class="stop"><div class="time">{clock(s.begin)}–{clock(s.leave)}</div>'
                    f'<div class="rail"><div class="node">{i}</div></div><div class="body">'
                    f'<div class="name">{e(a.name)}</div>'
                    f'<div class="meta">{e(kinds)}, {round(s.leave - s.begin)} min{e(opening)}</div>'
                    f'{"".join(tags)}</div></li>')
        prev_leave, here = s.leave, s.id
    spare = budget - it.total_minutes
    rows.append(f'<li class="stop end"><div class="time">{clock(it.total_minutes)}</div>'
                f'<div class="rail"><div class="node">■</div></div><div class="body"><div class="name">Done</div>'
                f'<div class="meta">{round(spare)} min to spare before {end_clock.strftime("%H:%M")}</div></div></li>')
    return '<ol class="route">' + "".join(rows) + "</ol>"


TIMES_FROM = {
    "walking": "walking routes from openrouteservice",
    "driving": "driving routes from openrouteservice, plus 8 minutes per leg to park",
    "walk_ride": "openrouteservice walking and driving routes, whichever is quicker per leg (8 minutes added per ride)",
    "transit": "CTA bus and 'L' timetable, typical weekday daytime service (data provided by Chicago Transit "
               "Authority), or walking when quicker",
}
if matrix.source == "straight-line":
    times_note = f"straight-line {matrix.mode} estimate (no route data in data/)"
elif matrix.mode != mode:
    times_note = f"{TIMES_FROM[matrix.mode]} (no {mode} data in data/)"
else:
    times_note = TIMES_FROM[mode]

def festivals_panel(month: int) -> None:
    """Festivals Wikivoyage places in this month: listed with links, not planned (dates move, most have no map point)."""
    events = sorted((a for a in cat.attractions if cat.categories[a.key] & UNPLANNABLE), key=lambda a: a.name)
    on, unknown = [], []
    for a in events:
        months = festival_months(a)
        row = {"Festival": a.name, "Wikivoyage says": a.hours or "(no dates given)", "District": a.district,
               "Link": a.url or None}
        if months is None:
            unknown.append(row)
        elif month in months:
            on.append({**row, "Months": ", ".join(MONTH_NAMES[m - 1][:3] for m in sorted(months))
                       if len(months) < 12 else "all year"})
    st.subheader(f"Festivals that may be on in {MONTH_NAMES[month - 1]}")
    links = {"Link": st.column_config.LinkColumn("Link", display_text="website")}
    if on:
        st.dataframe(pd.DataFrame(on)[["Festival", "Months", "Wikivoyage says", "District", "Link"]],
                     hide_index=True, width="stretch", column_config=links)
    else:
        st.write(f"Wikivoyage lists no festivals for {MONTH_NAMES[month - 1]}.")
    if unknown:
        with st.expander(f"{len(unknown)} festivals whose month Wikivoyage does not give"):
            st.dataframe(pd.DataFrame(unknown), hide_index=True, width="stretch", column_config=links)
    st.caption("Festivals are not added to the route: their dates change every year and most have no map location. "
               "Months are read from Wikivoyage's text and may be out of date, so check the website before you go.")


def add_pick(key: str) -> None:
    """Callback for a search result's Add button."""
    picks.setdefault(key, {"how": "must", "score": 5.0})
    st.session_state.pop("_pick_names", None)  # the full list below re-reads picks


def set_start(key: str) -> None:
    """Callback for a "Start here" box: tick one place to start there; untick it to go back to the default."""
    st.session_state["start_key"] = key if st.session_state[f"st_{key}"] else DEFAULT_START
    for other in picks:
        if other != key:
            st.session_state.pop(f"st_{other}", None)  # redrawn from start_key: only one box stays ticked


def sync_picks_from_list() -> None:
    """Callback for the full list: added names become must-see, removed names are dropped."""
    chosen = {key_of[n] for n in st.session_state["_pick_names"]}
    for key in list(picks):
        if key not in chosen:
            del picks[key]
            st.session_state.pop(f"st_{key}", None)
            if st.session_state.get("start_key") == key:
                st.session_state["start_key"] = DEFAULT_START
    for key in chosen:
        picks.setdefault(key, {"how": "must", "score": 5.0})


def picks_panel() -> None:
    """Search for places by any name, add them, and say how much each matters, how long to stay, and where to start."""
    st.markdown(f"**Starting at {start_name}.** "
                + ("" if start_key in picks else "To start somewhere else, add that place below and tick "
                                                 "\"Start here\"."))
    with st.expander(f"Places you don't want to miss ({len(picks)})", expanded=bool(picks)):
        query = st.text_input("Search for a place",
                              placeholder="A name, part of one, or a word about it: 'art inst', 'the Bean', 'Willis'")
        if query:
            found = search(plannable, query, limit=6)
            if not found:
                st.caption("No match. Try fewer or different words, or pick from the full list below.")
            for m in found:
                a = m.attraction
                left, right = st.columns([5, 1])
                left.markdown(f"**{a.name}**, {a.district} ({m.why})")
                right.button("Added" if a.key in picks else "Add", key=f"add_{a.key}", on_click=add_pick,
                             args=(a.key,), disabled=a.key in picks)
        if "_pick_names" not in st.session_state:
            st.session_state["_pick_names"] = sorted(cat.by_key[k_].name for k_ in picks)
        st.multiselect("Or pick from the full list (type to filter)", names, key="_pick_names",
                       on_change=sync_picks_from_list)
        for key in sorted(picks, key=lambda k_: cat.by_key[k_].name):
            a, v = cat.by_key[key], picks[key]
            default_min = visit_minutes(cat.categories[key], visit_overrides)
            c0, c1, c2, c3, c4 = st.columns([1.7, 3, 3, 2, 2])
            c0.checkbox("Start here", value=key == start_key, key=f"st_{key}", on_change=set_start, args=(key,),
                        help="Begin the day here. A must-see start is your first stop; otherwise it is only where "
                             "you set off from.")
            c1.markdown(f"**{a.name}**" + (" · your start" + (", first stop" if v["how"] == "must" else "")
                                           if key == start_key else ""))
            how = c2.radio("How much it matters", ["Must see", "My own score"], key=f"mh_{key}",
                           index=0 if v["how"] == "must" else 1, horizontal=True,
                           help="Must see: the plan fits in every must-see place it can before anything else. "
                                "My own score: weigh it like your interests, with the score you give it.")
            v["how"] = "must" if how == "Must see" else "score"
            if v["how"] == "score":
                v["score"] = c3.slider("Score", 0.0, 5.0, float(v["score"]), 0.5, key=f"ms_{key}")
            c4.number_input("Minutes there", 5, 600, int(place_minutes.get(key, default_min)), 5, key=f"mm_{key}",
                            on_change=set_place_minutes, args=(key, default_min, "mm_"),
                            help=f"Usual for its kind of place: {default_min} min.")


def missed_picks(problem, best: Itinerary) -> None:
    """Say which must-see places did not make it into the plan, and why."""
    visited = set(best.order)
    for key, v in picks.items():
        if v["how"] != "must" or key in visited:
            continue
        a = cat.by_key[key]
        visit = place_minutes.get(key) or visit_minutes(cat.categories[key], visit_overrides)
        why = cat.why_not_visitable(key, start_key, budget, matrix, weekday, start_minute, visit)
        st.warning(f"{a.name} is not in the plan: " + (why or "it does not fit in the time available together with "
                                                             "your other must-see places."))


def trip_page() -> None:
    """For travellers: plan a day, and browse every attraction."""
    how_label = {"walking": "on foot", "driving": "by car", "walk_ride": "on foot and by taxi",
                 "transit": "by CTA bus, train and on foot"}[mode]
    st.html(CSS + f'<div class="hero"><div class="flagline"></div>'
            f'<h1>{trip_date.strftime("%A")} in Chicago</h1>'
            f'<p>{start_clock.strftime("%H:%M")} to {end_clock.strftime("%H:%M")}, {how_label}, starting at '
            f'{html.escape(start_name)}. Tell the sidebar what you enjoy; the plan fits in as much of it as the day '
            f'allows.</p></div>')
    tab_plan, tab_explore = st.tabs(["Plan a day", "Explore attractions"])

    # ---------------------------------------------------------------- 1. plan a day

    with tab_plan:
        picks_panel()
        problem, start_note = safe_problem()
        if start_note:
            st.info(start_note)
        if not problem.candidates and problem.start_visit is None:
            st.warning("No attraction matches your interests within the time available. "
                       "Raise some interest sliders or allow more time.")
        else:
            stats = SearchStats()
            t0 = time.perf_counter()
            best = backtracking(problem, stats)
            ms = 1000 * (time.perf_counter() - t0)
            c1, c2, c3, c4 = st.columns(4)
            c1.metric("Stops", len(best.stops))
            c2.metric("Interest value", f"{problem.value(best):.1f}",
                      help="Sum over stops of interest weight x hours spent there")
            c3.metric("Time used", f"{best.total_minutes / 60:.1f} of {hours:g} h")
            moving = sum(s.arrive - prev for s, prev in zip(best.stops, [0.0] + [x.leave for x in best.stops]))
            c4.metric("On the move", f"{moving:.0f} min",
                      help=f"Time spent travelling between places. Planned in {ms:.0f} ms "
                           f"({stats.nodes:,} partial routes searched).")
            if best.stops:
                missed_picks(problem, best)
                left, right = st.columns([5, 6], gap="large")
                with left:
                    st.html(route_html(best, problem))
                with right:
                    pts = [(cat.by_key[start_key].lat, cat.by_key[start_key].lon)] + \
                          [(cat.by_key[s.id].lat, cat.by_key[s.id].lon) for s in best.stops]
                    show_map(route_layers(best, [200, 16, 46], problem), pts)
                with st.expander("Every detail as a table"):
                    st.dataframe(itinerary_table(best, problem), hide_index=True, width="stretch")
                pool = (f"the {len(problem.candidates)} places closest to {start_name}" if selection == "nearest" else
                        f"the {len(problem.candidates)} most worthwhile places around {start_name}")
                hours_note = ("Opening hours ignored." if weekday is None else
                              f"Opening hours for {day_choice} are respected where Wikivoyage gives them in a form "
                              "the app can read; \"unknown\" hours are treated as open, so check those before you go.")
                st.caption(f"The best route among {pool} that match your interests (grey dots on the map). "
                           f"{hours_note} Travel times: {times_note}.")
            else:
                st.info("Nothing fits: every matching place takes longer to reach and visit than the time available.")

        festivals_panel(trip_date.month)

    # ---------------------------------------------------------------- 2. explore attractions

    with tab_explore:
        f1, f2, f3 = st.columns([2, 2, 1])
        query = f1.text_input("Search names and descriptions")
        chosen_cats = f2.multiselect("Categories", CATEGORIES, format_func=lambda c: LABELS[c])
        kinds = f3.multiselect("Listing type", ["see", "do"], default=["see", "do"])
        districts = sorted({a.district for a in cat.attractions})
        chosen_districts = st.multiselect("Districts", districts)
        rows = []
        for a in cat.attractions:
            cats_a = cat.categories[a.key]
            if query and query.lower() not in (a.name + " " + a.description).lower():
                continue
            if chosen_cats and not (cats_a & set(chosen_cats)):
                continue
            if a.kind not in kinds or (chosen_districts and a.district not in chosen_districts):
                continue
            rows.append({"Name": a.name, "District": a.district, "Type": a.kind,
                         "Categories": ", ".join(LABELS[c] for c in sorted(cats_a)) or "(none)",
                         "Price": a.price, "Hours": a.hours, "On map": cat.on_map(a), "key": a.key})
        df = pd.DataFrame(rows)
        st.write(f"{len(df)} of {len(cat.attractions)} attractions")
        if not df.empty:
            st.dataframe(df.drop(columns="key"), hide_index=True, width="stretch", height=320)
            mapped = [cat.by_key[k_] for k_ in df["key"] if cat.on_map(cat.by_key[k_])]
            if mapped:
                layer = pdk.Layer("ScatterplotLayer", [{"lon": a.lon, "lat": a.lat, "name": a.name} for a in mapped],
                                  get_position="[lon, lat]", get_radius=70, get_fill_color=[31, 119, 180, 180],
                                  pickable=True)
                show_map([layer], [(a.lat, a.lon) for a in mapped])
            pick = st.selectbox("Details for", df["Name"].tolist())
            a = cat.by_key[df.loc[df["Name"] == pick, "key"].iloc[0]]
            st.subheader(a.name)
            st.write(a.description or "(no description)")
            st.markdown(f"**District:** {a.district} · **Section:** {a.section or '-'} · **Price:** {a.price or '-'} · "
                        f"**Hours:** {a.hours or '-'}")
            if a.hours:
                h = cat.hours(a.key)
                st.caption("Read as: " + ("could not be read with confidence, so the planner treats it as always open"
                                          if h is None else
                                          " · ".join(f"{d[:3]} {describe(h, i)}" for i, d in enumerate(DAY_NAMES))))
            if a.key in plannable_keys:
                default_min = visit_minutes(cat.categories[a.key], visit_overrides)

                st.number_input("Your visit time here (minutes)", 5, 600, int(place_minutes.get(a.key, default_min)), 5,
                                key=f"pm_{a.key}", on_change=set_place_minutes, args=(a.key, default_min, "pm_"),
                                help=f"Default for its category: {default_min} min. Used by the planner for this place "
                                     "only; reset under More options in the sidebar.")
            links = [f"[Website]({a.url})"] if a.url else []
            if a.wikidata:
                links.append(f"[Wikidata {a.wikidata}](https://www.wikidata.org/wiki/{a.wikidata})")
            links.append(f"[Wikivoyage: {CITY}/{a.district}](https://en.wikivoyage.org/wiki/{CITY}/{a.district.replace(' ', '_')})")
            st.markdown(" · ".join(links))
            if a.types:
                st.caption("Wikidata types: " + ", ".join(a.types))


# ---------------------------------------------------------------- for product analysis: compare planners

def compare_page() -> None:
    """For product analysis: the DS&A comparison (greedy vs backtracking, brute force for small inputs)."""
    st.header("Compare planners")
    st.caption("This page is for product analysis only, not for travellers: it shows how the exact planner "
               "behind \"Plan a day\" compares with a simple greedy rule. It uses the sidebar inputs but not "
               "your must-see places or own scores, so both planners solve the plain interest model.")
    st.write("Same input as the sidebar. Greedy takes the best interest value per added minute at each step; "
             "backtracking searches all orders with pruning and is exact.")
    if "compare_weights" not in st.session_state:
        st.session_state.compare_weights = None
    if st.button("Find an input near this start where greedy loses"):
        rng = random.Random()
        for _ in range(300):
            w = {c: rng.randint(0, 5) for c in PLAN_CATEGORIES}
            p, _ = safe_problem(w, personal=False)
            if p.candidates and backtracking(p).score > greedy(p).score:
                st.session_state.compare_weights = w
                break
        else:
            st.info("No such input found in 300 random tries near this start; try another start or budget.")
    w_used = st.session_state.compare_weights or weights
    if st.session_state.compare_weights:
        st.caption("Using random interest weights: " +
                   ", ".join(f"{LABELS[c]} {v}" for c, v in w_used.items() if v) +
                   ". Change any sidebar slider and press the button again, or reset.")
        if st.button("Reset to my sidebar weights"):
            st.session_state.compare_weights = None
            st.rerun()
    p, _ = safe_problem(w_used, personal=False)
    if not p.candidates:
        st.warning("No candidates for this input.")
    else:
        results = {}
        for name, fn in (("Greedy", greedy), ("Backtracking", backtracking)):
            stats = SearchStats()
            t0 = time.perf_counter()
            it = fn(p, stats) if fn is backtracking else fn(p)
            results[name] = (it, 1000 * (time.perf_counter() - t0), stats.nodes if fn is backtracking else None)
        if len(p.candidates) <= 8:
            t0 = time.perf_counter()
            bf = brute_force(p)
            results["Brute force"] = (bf, 1000 * (time.perf_counter() - t0), None)
        table = pd.DataFrame([{"Planner": n, "Interest value": round(it.score, 2), "Stops": len(it.stops),
                               "Time used (min)": round(it.total_minutes), "Running time (ms)": round(ms, 1),
                               "Nodes searched": f"{nodes:,}" if nodes else "-"} for n, (it, ms, nodes) in results.items()])
        st.dataframe(table, hide_index=True, width="stretch")
        g, b = results["Greedy"][0], results["Backtracking"][0]
        if b.score > g.score:
            st.error(f"Greedy loses {100 * (1 - g.score / b.score):.0f}% of the reachable interest value on this input.")
        else:
            st.success("Greedy finds an optimal itinerary on this input.")
        if len(p.candidates) > 8:
            st.caption(f"Brute force runs only for n ≤ 8 here (n = {len(p.candidates)}); "
                       f"it tries every order of every subset. Limit in code: {BRUTE_FORCE_LIMIT}.")
        left, right = st.columns(2)
        pts = [(cat.by_key[start_key].lat, cat.by_key[start_key].lon)] + \
              [(cat.by_key[c.id].lat, cat.by_key[c.id].lon) for c in p.candidates]
        with left:
            st.markdown("**Greedy**")
            st.dataframe(itinerary_table(g, p)[["#", "Attraction", "Arrive", "Value"]] if g.stops else pd.DataFrame(),
                         hide_index=True, width="stretch")
            show_map(route_layers(g, [255, 127, 14], p), pts, width_px=330)
        with right:
            st.markdown("**Backtracking (optimal)**")
            st.dataframe(itinerary_table(b, p)[["#", "Attraction", "Arrive", "Value"]] if b.stops else pd.DataFrame(),
                         hide_index=True, width="stretch")
            show_map(route_layers(b, [200, 16, 46], p), pts, width_px=330)


st.session_state["_compare_page"] = compare_page  # ui/compare.py calls it: same inputs and helpers as this run
pages = st.navigation({
    "For travellers": [st.Page(trip_page, title="Plan your trip", icon="🗺️", default=True)],
    "For product analysis": [st.Page("ui/compare.py", title="Compare planners", icon="⚖️", url_path="compare")],
})
pages.run()
