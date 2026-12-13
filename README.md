# Interest-aware itinerary planner (SI 507 capstone)

By Leyi Chen (leyic), SI 507, Fall 2026.

Pick which Chicago attractions to visit, and in what order, so that a day is worth as much as possible to you
without running over the hours you have. Attractions come from Wikivoyage and Wikidata; the exact planner is
backtracking with pruning, compared against a greedy heuristic. Details: [SPEC.md](SPEC.md). Measurements:
[docs/results.md](docs/results.md). AI use: [AI_LOG.md](AI_LOG.md).

## Install

Needs Python 3.10 or newer and git.

```bash
git clone https://github.com/whale021140/si507-itinerary-planner.git
cd si507-itinerary-planner
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Data

The data is already in the repository, so nothing needs to be downloaded:

- `data/attractions_chicago.jsonl`: 359 attractions from Wikivoyage, enriched from Wikidata.
- `data/matrix_chicago_walking_ors.json` and `data/matrix_chicago_driving_ors.json`: real walking and driving times
  between the plannable places, from openrouteservice.
- `data/matrix_chicago_transit_gtfs.json`: public-transit times built from the CTA timetable.

The app says which source it is using at the top of the page.

To fetch the attractions again from the live APIs (a few minutes; Wikimedia may slow down shared networks):

```bash
python load_data.py
```

Optional, rebuild the travel times (needs a free key from https://openrouteservice.org/dev/#/signup):

```bash
export ORS_API_KEY="your key"      # Windows PowerShell: $env:ORS_API_KEY="your key"
python build_matrix.py             # walking; add --mode driving for driving
```

Optional, rebuild the transit times (no key; downloads the CTA timetable, about 50 MB, then about 20 seconds):

```bash
python build_transit_matrix.py
```

## Run the tests

```bash
pytest
```

182 tests, about 30 seconds. To check that the tests catch deliberately broken code (about 15 minutes):

```bash
python tools/mutation_check.py
```

## Start the interface

```bash
streamlit run app.py
```

Then open the address it prints (usually http://localhost:8501). Three modes on two pages (switch pages at the
top of the sidebar):

Page "Plan your trip", for travellers:

1. **Plan a day**: set the start and finish times, date, how to get around (walking, driving, walk + taxi, public
   transit) and what you enjoy in the sidebar. The day is drawn as a route, stop by stop, with how each leg is
   travelled, waits, that day's opening hours, and a map beside it. Places closed that day are skipped. Under
   "Places you don't want to miss", search for a place by any part of its name, a misspelling or a nickname
   ("the Bean"), or pick it from the full list; mark it must see or give it your own score, set your time there,
   and tick "Start here" to begin the day at it (otherwise the day starts at Millennium Park). Below the route, the
   festivals that may be on that month are listed with links. Under "More options" you can let the planner choose
   among the most worthwhile places instead of the closest ones.
2. **Explore attractions**: search and filter all 359 places, then open one for its description, hours, price and
   links, and set your own visit time for it (the planner then uses that instead of the category default).

Page "Compare planners", for product analysis only:

3. **Compare planners**: greedy and backtracking side by side on the same sidebar inputs; the button finds an input
   where greedy loses.

## Reproduce the measurements

```bash
python experiments.py              # about 1 minute; rewrites docs/results.md
```

## Layout

```
app.py                    Streamlit interface: travellers' page (plan, explore) and product-analysis page
ui/compare.py             the product-analysis page entry (its body is compare_page() in app.py)
load_data.py              fetch attractions from Wikivoyage and Wikidata
build_matrix.py           build the travel-time matrix (openrouteservice or straight line)
build_transit_matrix.py   build transit times from the CTA timetable
experiments.py            greedy vs exact, running time vs n, dominance ablation, hours, selection
itinerary/models.py       Attraction and its invariants
itinerary/wikivoyage.py   district pages, listing parser, de-duplication
itinerary/wikidata.py     SPARQL enrichment
itinerary/http.py         HTTP with cache and retries
itinerary/interests.py    categories, visit minutes, interest weights
itinerary/hours.py        opening-hours text -> weekly time windows (or "unknown")
itinerary/festivals.py    festival text -> months it may be on (or "unknown")
itinerary/travel.py       TravelMatrix: straight line, openrouteservice, quickest of several modes
itinerary/transit.py      transit network from a GTFS timetable; Dijkstra
itinerary/search.py       find a place by partial name, misspelling or a word from its description
itinerary/catalog.py      a city's attractions; builds a planning Problem from user choices
itinerary/planner.py      Candidate, Problem, Itinerary; greedy, backtracking, brute force
tests/                    pytest suite and real-data fixtures
tools/mutation_check.py   injects bugs and checks the tests catch them
```

Wikivoyage text is licensed CC BY-SA; Wikidata is CC0; transit data provided by Chicago Transit Authority; map
tiles © OpenStreetMap contributors, © CARTO.
