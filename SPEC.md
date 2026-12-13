# SPEC: interest-aware one-day itinerary planner

## 1. What the system claims to do

Given a city's attractions, a start point, how much the user likes each kind of attraction, and how many hours
they have, the system picks which attractions to visit and in what order so that the day is worth as much as
possible to that user, without running over the time available. First and only tested city: Chicago.

**Inputs** (Streamlit sidebar)
- Start: one of the 266 plannable attractions, chosen by ticking "Start here" next to a place in the list of places
  the user does not want to miss (Millennium Park until one is ticked). The day begins there at minute 0. A must-see
  start is the first stop and its visit time and value count; otherwise it is only where the day sets off from.
- Start and finish times (in 30-minute steps; the budget is the time between them), and the date of the trip. The
  date sets the day of the week for opening hours (which can be switched off) and the month for festivals.
- How to get around: walking; driving; walk + taxi (each leg walks or rides, whichever is quicker); public transit
  (CTA buses and trains, walking when quicker).
- Interest score per category, 0 to 5 in steps of 0.5, for nine categories (museums, art and galleries, architecture,
  parks and nature, history and landmarks, theater and music, sports, tours and activities, other attractions).
- More options: how many places the planner chooses from (k, default 12); which places those are (the closest to the
  start, or the most worthwhile: best value per minute from the start); minutes usually spent per category.
- Optional: the user's own visit time for any single place (set in the Explore tab or the must-see list), which
  overrides its category default.
- Optional: places the user does not want to miss, found with a search box that tolerates partial names,
  misspellings and nicknames (`itinerary/search.py`: "art inst", "wrigly field", "the Bean") or picked from the full
  list. Each one is either **must see** or gets the user's **own score** (0 to 5) instead of its category weight.

**Value model.** A stop is worth *w x h*: the user's weight for its category (the highest weight among its
categories) times the hours spent there. A 2-hour museum rated 5 is worth 10; a 30-minute facade rated 3 is
worth 1.5. The day's interest value is the sum over its stops.

**Outputs**
- An itinerary: ordered stops with arrival and departure times, travel minutes and how each leg is travelled,
  waiting and visit minutes, value, that day's opening hours, and a map.
- The total interest value and total time used, which never exceeds the budget.
- The festivals Wikivoyage places in the trip's month, with links. They are listed, not planned (2.5).

The interface has three modes on two pages. For travellers: (1) plan a day with the exact planner, (2) explore and
filter all 359 attractions with a detail view. For product analysis only, on a separate page: (3) compare greedy with backtracking
(and brute force when n <= 8) on the same inputs, with a button that finds an input where greedy loses.

**Opening hours.** Unless they are switched off, a place may be visited only inside its opening hours that day:
the user waits if they arrive early, and the whole visit must end by closing time. Places closed that day are left
out. Hours come from free text (2.5); a place whose text cannot be read with confidence is treated as open.

**Must-see places.** Every must-see place that can be reached and visited on its own is a candidate, beyond the k.
Its candidate score carries a bonus larger than the value of all candidates together, so the objective becomes
lexicographic: first visit as many must-see places as fit, then the most value, then the least time. The planners
are unchanged; the bonus is removed before any value is shown. A must-see place that cannot be visited at all
(closed that day, too far for the day) or that does not fit with the others is named with the reason. Places with
the user's own score are always candidates too, without a bonus.

**Guaranteed:** for the candidates the planner is given, the travel matrix in use, the visit minutes and the
opening hours as parsed, the backtracking itinerary visits as many must-see places as any feasible itinerary, and
among those has the highest interest value, and among those the least total time. Every planner's itinerary fits the budget and the parsed hours.

**Not guaranteed:** that the day is best over all 266 places (only k candidates are searched); that a place is
open when its hours could not be parsed (200 of 266 plannable places), or on holidays and in other seasons; that
travel times match the day's traffic or the transit timetable at that hour; that the keyword categories are right for every place.

## 2. Data contract

### 2.1 Wikivoyage (attractions)

- **Source:** [Wikivoyage API](https://en.wikivoyage.org/w/api.php). `list=allpages` with prefix `Chicago/` and
  `apfilterredir=nonredirects` gives the 21 district articles; `action=parse&prop=wikitext` gives each article.
- **Fields used:** from every `{{see}}`, `{{do}}`, and `{{listing}}` with `type=see` or `type=do`: `name`, `lat`,
  `long`, `wikidata`, `hours`, `price`, `url`, `content`, and the heading the listing sits under.
- **Cleaning** (`itinerary/wikivoyage.py`, `itinerary/models.py`):
  - D1. Eat, drink, buy and sleep listings are dropped.
  - D2. A listing with an empty name is dropped.
  - D3. Wiki markup is stripped from text (`[[links]]` keep their text; bold and italics removed).
  - D4. Coordinates are kept only as a valid pair (lat in [-90, 90], lon in [-180, 180]); otherwise both are missing.
  - D5. A Wikidata id is kept only if it matches `Q<digits>` (a lower-case `q` is upper-cased).
  - D6. Duplicates: two listings are one place if they share a Wikidata id, or have the same normalized name
    (case, accents, punctuation and a leading "The" ignored) without carrying two different ids. The first listing
    wins; later ones only fill its empty fields.
- **Assumptions:** listings are community-edited and can be wrong or stale; hours and prices are free text.
- **Result for Chicago:** 360 listings, 359 attractions after merging 1 duplicate; 273 have coordinates. One of
  them is a typo (Black Ensemble Theater at latitude 1.96 instead of 41.96, in the Atlantic): a place farther from the
  median of all coordinates than 5 x the 95th-percentile distance (at least 30 km) is kept off the map and out of
  planning. The limit is relative so that a larger city keeps its outlying sights; for Chicago it is 77 km, the
  farthest real attraction is 25 km away and the typo 4,438 km. A finer check compares each listing with the rest of
  its own district: more than 8 x the district's 75th-percentile distance from its median point, and more than 5 km,
  counts as misplaced. It catches Graceland Cemetery (placed in Lake Michigan, 13.7 km from the rest of Uptown) and
  Midway Park (the Midway Plaisance in Hyde Park, placed 17.8 km away in Austin); the next most distant listing is
  4.4 km from its district. 3 listings are misplaced in all.
  Saved to `data/attractions_chicago.jsonl` (committed, so graders need no network).

### 2.2 Wikidata (types and missing coordinates)

- **Source:** [Wikidata SPARQL endpoint](https://query.wikidata.org/), one query per 50 ids.
- **Fields used:** P31 "instance of" English labels; P625 coordinates.
- **Transform:** WKT `Point(lon lat)` is read as (lat, lon). Wikidata coordinates fill a place only where Wikivoyage
  had none (15 places). Types are used for categories only.

### 2.3 openrouteservice (walking and driving times)

- **Source:** [openrouteservice Matrix API](https://giscience.github.io/openrouteservice/api-reference/endpoints/matrix/)
  at `api.heigit.org/openrouteservice` (the old `api.openrouteservice.org` host now answers 410 Gone), profile
  profiles `foot-walking` and `driving-car`, run once each by `python build_matrix.py [--mode driving]` with a free
  key in `ORS_API_KEY`. Both results are committed (`data/matrix_chicago_walking_ors.json`,
  `data/matrix_chicago_driving_ors.json`), so graders need no key.
- **Fields used:** `durations` (seconds), converted to minutes. Locations are sent as [lon, lat].
- **Transform:** requests are chunked so sources x destinations <= 3,500. A pair ORS cannot route (null) gets the
  straight-line estimate and is counted. Each routed driving leg gets 8 minutes for parking and walking to the door.
- **Result for Chicago:** 269 x 268 = 72,092 directed pairs per mode in 21 requests (built before the district check,
  so 3 extra places). 1,070 pairs (1.5%) had no route, all of them to or from Graceland Cemetery and Black Ensemble
  Theater, the misplaced listings above; with those excluded, every pair the planner uses is routed.
- **Walk + taxi** is computed when loaded: per pair, the quicker of the walking and driving matrices.
- **Fallback when a file is absent** (a fresh city): great-circle distance x detour factor / speed: walking
  4.8 km/h x 1.25; driving 24 km/h x 1.35 + 8 minutes per leg. These are assumptions. Checked against ORS, the
  walking estimate is about 14% too slow on the median pair (ORS / estimate: median 0.875, 10th percentile 0.81,
  90th percentile 1.02), and the driving estimate about 30% too slow (median 0.685, 10th percentile 0.49,
  90th percentile 1.00).

### 2.4 CTA timetable (public transit times)

- **Source:** the Chicago Transit Authority's GTFS feed
  ([developer page](https://www.transitchicago.com/developers/); data provided by Chicago Transit Authority), about
  50 MB, downloaded by `python build_transit_matrix.py`. No key. The result,
  `data/matrix_chicago_transit_gtfs.json`, is committed; the feed itself is not.
- **Fields used:** stops (coordinates), trips (route, direction, service day), stop_times (times along each trip),
  calendar (which services run on a given day).
- **Transform** (`itinerary/transit.py`): a typical weekday (a Wednesday) between 10:00 and 16:00. Ride time between
  consecutive stops = median over trips; boarding costs half the headway at that stop (expected wait, at most 15
  minutes). Walking (straight-line estimate) connects each place to stops within 1 km and stops within 250 m of each
  other. Dijkstra from each place gives walk + wait + ride + walk; a pair uses transit only when it beats the walking
  matrix by at least 5 minutes, else walks.
- **Assumptions:** daytime weekday service levels all day and every day; expected waits, not actual departure
  times; CTA only (no Metra commuter rail). Spot checks from Millennium Park: Wrigley Field 31 minutes, Garfield
  Park Conservatory 28, Museum of Science and Industry 42.
- **Result for Chicago:** 24,692 nodes and 115,212 edges; 266 x 265 pairs, 64,680 of them by transit; built in about
  20 seconds.

### 2.5 Derived data

- **Categories** (`itinerary/interests.py`): keyword rules on Wikidata types, the Wikivoyage heading and the name,
  matched on word boundaries. In a name, "park" counts only as the last word ("Grant Park" yes, "Park West Gallery"
  no). The 26 attractions no rule matches go to "other attractions" (21 of them plannable), so a user can still
  choose them.
- **Plannable** = plausible coordinates, and not an event or festival (those happen on particular dates): 266 of 359.
- **Festivals** (`itinerary/festivals.py`): the 16 events are not planned, because their dates move every year and
  12 of them have no coordinates. The months each may be on are read from its hours text, else its description:
  month names and ranges ("June–August"), holidays with a fixed month (St Patrick's Day, Independence Day, Labor
  Day, ...), "summer", "school year". "May" as a verb does not count. 11 festivals get months; for the other 5
  (for example Lollapalooza, Blues Fest) Wikivoyage gives none, and the app says so instead of guessing.
- **Visit minutes:** museums 120, art 75, architecture 30, parks 60, history 40, theater and music 150, sports 180,
  tours and activities 90, other 45; a place takes its longest category. These are assumptions:
  no source we can use gives typical time spent (Google's "people typically spend" is not in its API, and only 3 of
  266 Wikivoyage descriptions state a duration). So the user can change them per category, and per place.
- **Opening hours** (`itinerary/hours.py`): the `hours` text is read into weekly windows when it has the common
  shape "<days> <time>-<time>" ("Mon-Sat 10AM-5PM, Thu 10AM-8PM, Sun noon-5PM"). Later mentions of a day override
  earlier ones; days never named are closed; "closed Mon" closes Monday; "Thu to 8PM" moves Thursday's closing time.
  Text is marked unknown rather than guessed when it is seasonal or month-specific, gives box-office, show, service or
  tour times, gives separate hours for parts of a place, uses sunrise/sunset or "by appointment", or uses one-letter
  days ("T-Sun"). Of 266 plannable places, 140 have hours text and 66 are read; the app shows how each was read.

## 3. DS&A decision

### The problem

Choose an ordered subset of n candidates that maximizes total value subject to travel + waiting + visit time <=
budget, starting from a fixed place, with each visit inside one of the place's opening windows. This is the
orienteering problem with time windows, which is NP-hard. Travel times are stored in a
`TravelMatrix`: a dense table with a dict from place id to row, so each lookup is O(1).

### Chosen: backtracking with pruning (`itinerary/planner.py: backtracking`)

Depth-first search over orders, started from the greedy itinerary as the incumbent, children tried best value per
minute first, with three prunes:

1. **Budget and hours:** a candidate is tried only if travel to it, any wait for it to open, and its visit still fit
   before it closes and within the budget.
2. **Dominance:** two partial itineraries that visited the same set and stand at the same place have the same value.
   The one that got there earlier can do everything the later one can (it can always wait), so a memo from (visited
   set as a bitmask, place) to the least time seen cuts any branch that arrives no earlier.
3. **Bound:** every unvisited candidate costs at least its visit time plus its cheapest way in (waiting only adds to
   that). A fractional knapsack over those costs bounds the value still reachable; a branch is cut when that bound
   cannot beat the best itinerary, or can only tie it while already using more time.

All three cut only branches that cannot contain a better itinerary, so the result is optimal (checked against brute
force in the tests, with and without opening hours).

### Alternative considered: greedy (`greedy`)

From the current place, repeatedly add the candidate with the best value per added minute (travel + visit) that
still fits. It is fast and usually good, but it commits early. The test `TRAP` input shows the failure mode: the
candidate with the best ratio sits next to the start but far from two others, so greedy scores 5 while the optimum
(skip it, visit the two others) scores 8. On real Chicago inputs with openrouteservice walking times (300 random
starts, weights and budgets, n = 12), greedy was worse in **141 of 300 cases (47%)**, losing 8.2% of the value on
average when worse and up to 35.0% (`docs/results.md`, section 1).

A third planner, **brute force** (every subset in every order), is kept only as a test oracle and timing baseline.

### Time complexity

n = candidates (k), P = plannable places (266), L = Wikivoyage listings (360), Q = Wikidata ids (221).

| Operation | Chosen approach | Alternative |
| --- | --- | --- |
| Parse and de-duplicate listings | O(L) with dict lookups by Wikidata id and normalized name | Pairwise comparison, O(L^2) |
| Travel time between two places | O(1) matrix lookup | Recompute great-circle distance each time, O(1) but slower; an API call per pair is infeasible |
| Build the matrix | P^2 cells; ORS: ceil(P / floor(3500 / P)) requests (21 for Chicago) | One request per pair: about 72,000 requests |
| Select candidates | O(P log P) sort by travel time (or value per minute) from the start | none |
| Transit times | Dijkstra from each place over the stop graph: O(P (V + E) log V), V = 24,692, E = 115,212 | Routing each pair separately: P^2 searches |
| Opening check per step | O(w) over the place's windows that day (w is 1 or 2 here) | none |
| Plan: greedy | O(n^2) lookups | n/a |
| Plan: backtracking | Worst case exponential. Without dominance up to the sum over r of n!/(n-r)! orders; with it, each (visited set, place) state is expanded only when reached earlier than before, so work follows the 2^n x n states, each expansion costing O(n log n) for the bound | Brute force: always visits all sum over r of n!/(n-r)! orders, each timed in O(r) |
| Plan memory | O(2^n x n) memo entries in the worst case | Brute force: O(n) |

Measured (`docs/results.md`, section 2, 30 inputs per n; exact figures vary slightly between runs and machines):
backtracking's median time stays around 6 ms or less up to n = 18 and its slowest run under 0.5 s, while brute
force takes about 0.6 s at n = 8 and, extrapolated from the number of orders, about a minute at n = 10 and hours at
n = 12. Removing the dominance prune makes the slowest n = 10 run several times slower (section 3). At the app's
default k = 12 the slowest measured plan took about 0.1 s.

### What the extra inputs change (`docs/results.md`, sections 4 and 5)

- **Opening hours.** On a Saturday from 09:00, 105 of 300 plans made without hours (35%) would send the user
  somewhere closed or too late to finish the visit; 34 of them visit a place closed all day. Respecting hours costs
  0.7% of the value on average (48 inputs lose anything, at most 20.5%).
- **Candidate selection.** Choosing the k places with the best value per minute from the start instead of the k
  nearest lets the planner reach farther (median farthest candidate 60 minutes instead of 23) and gives a higher
  optimum in 134 of 300 inputs (lower in 74), +6.9% on average. Nearest stays the default because it keeps the day
  compact and is the setting the greedy comparison uses; the user can switch.

## 4. Falsification line

If, for any input with at most 9 candidates, `backtracking` returns an itinerary with a lower interest value than
`brute_force`, or any planner returns an itinerary whose total time, recomputed from the travel matrix, exceeds the
budget, or that visits a place outside its parsed opening hours, then the planner does not meet this spec.

Checked by `tests/test_planner.py::test_backtracking_matches_brute_force_on_real_inputs` (40 real Chicago inputs with
n = 7), `tests/test_planner.py::test_every_plan_fits_the_budget_and_is_consistent` (60 real inputs with n = 12),
`tests/test_hours_windows.py::test_backtracking_matches_brute_force_with_windows` (150 random inputs with opening
windows, closed days and two-window days) and `test_real_inputs_with_a_weekday_match_brute_force` (30 real inputs).

## 5. Evaluation

`pytest` runs 182 tests. Beyond the happy path they include an exhaustive oracle on real data, a hand-built input
where greedy is provably not optimal, invariant checks on every domain class, HTTP retry and cache behaviour with
fake servers, the hours parser on real and hand-made text, the transit network on a hand-made timetable, place search
(partial, misspelt and nickname queries), must-see places checked against every feasible order, and the Streamlit
app (both pages) run headless.
`python tools/mutation_check.py` injects 31 plausible bugs (for example: the bound uses costs that are too high,
dominance ignores arrival time, brute force tries one order per subset, ORS gets lat/lon swapped, visits start
before opening or run past closing, closed days count as open); the suite catches all 31.

## 6. Limitations

- Walking and driving times are openrouteservice routes. Driving and taxi legs ignore the day's traffic; parking or
  waiting for a car is a flat 8 minutes.
- Transit times assume daytime weekday service with expected waits, and leave out Metra; evenings and weekends can
  be slower.
- Opening hours are read for 66 of 266 places; the other 200 are treated as open. Holidays, seasonal hours and last
  admission times are not modelled. Ticket availability, meals and weather are not modelled.
- Only k candidates are searched, so with "nearest" a far but loved place can be left out (the value-per-minute
  option reduces this).
- Categories come from keyword rules and can be wrong; 26 places fall into "other attractions".
