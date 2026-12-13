# AI_LOG

One entry for each session in which I used an LLM (Claude): the date, what I asked, and what I kept, what I changed, and why.

## 2026-12-04 — Spec, data loader, check-in

**Asked:** find the capstone spec on Canvas and summarize the grade mapping; build the first data loader for Chicago; write the combined proposal and check-in.

**What came back:** the Section 6.2 grade table; exploration of the Wikivoyage API (21 Chicago district articles, `{{see}}`/`{{do}}` templates with coordinates and Wikidata ids); `itinerary/models.py`, `http.py`, `wikivoyage.py`, `wikidata.py`, `load_data.py`; 42 tests on a saved real page and SPARQL response; a draft SPEC.md; the check-in text.

**Kept / changed / why:**

- Kept the loader and tests.
- Chose Chicago as the first city and A as the target grade.

## 2026-12-11 — Planners, experiments, interface, final docs

**Asked:** Help me implement the following parts of my plan using the final deliverables document as a guide.
The requirements for this session are summarized by module below.

- **Interest scoring and candidate selection:** Use the user's category ratings to score Chicago attractions
  and select up to k matching places for the planner to consider.
- **Travel times:** Calculate travel times from the starting point and between attractions. Build a reusable
  matrix so the planners can look up the time for each leg.
- **Itinerary planning:** Implement a greedy baseline and a backtracking algorithm that maximizes total value.
  Count both travel and visit time against the budget, avoid repeat visits, and use brute force to check
  the optimal value on small inputs.
- **Experiments:** Compare greedy and backtracking on the same inputs. Measure total itinerary value and
  runtime across different candidate set sizes and interest profiles.
- **Interface:** Build a Streamlit app where users can set their starting point, time budget, and interests.
  Show the stops in order, travel and visit times, and the itinerary's total value.
- **Testing:** Add tests for scoring, route feasibility, and optimality on small inputs. Extend mutation
  testing to check whether the tests catch errors in the new modules.
- **Documentation:** Describe the scoring rules, constraints, algorithms, and limitations in `SPEC.md`.
  Explain how to set up the project, run the tests, and launch the app in `README.md`.

**What came back:** `interests.py`, `travel.py`, `catalog.py`, `planner.py` (greedy, backtracking, brute force),
`build_matrix.py`, `experiments.py`, `app.py`, 51 more tests, more mutants in `tools/mutation_check.py`, and the final
SPEC.md and README.md. Design changes it made while building, each after checking results:

- Candidate selection changed from "k highest-weighted places" to "k nearest matching places". With the first rule all
  candidates had the same weight, and greedy always tied the optimum, so the comparison measured nothing.
- The value of a stop changed from "category weight" to "weight x hours spent". With the first rule the best plan for
  someone who rates museums 5 was eight 30-minute building stops and one museum.
- A dominance prune (memo on visited set and current place) was added to backtracking after a timing run found a
  3.7-second plan at n = 10; with it the slowest n = 10 plan took about 0.1 s.
- A bug in the mutation tool was found and fixed: the tool copied the repo without `data/`, so the real-data tests
  failed for every mutant and every mutant looked "caught". The tool now checks that the unmutated copy passes first.

**Kept / changed / why:** I kept all of it. When I opened the app myself, I found it hard to use as a traveller, which led to the interface redesign below.

## 2026-12-12 — Real walking times

**Asked:** help running `build_matrix.py` with my openrouteservice key (where to find the key, shell errors).

**What came back:** fixes for my shell commands (zsh does not treat `#` as a comment; a missing closing quote); the finding that `api.openrouteservice.org` now answers 410 Gone, and a code change to use `api.heigit.org` first. I ran the script myself with my key and pushed `data/matrix_chicago_walking_ors.json`. It then reran the experiments on real walking times and updated SPEC.md and docs/results.md.

**Kept / changed / why:** kept the new host and the committed walking matrix, so graders can run the app without a key. I never shared the key in the chat.

## 2026-12-12 — Fixing the known limitations

**Asked:** what weaknesses the project still had. Claude listed the known limitations in SPEC.md and offered four fixes: opening hours, start as a stop plus category fixes, smarter candidate choice, real driving times. I chose all four.

**What came back:**

- Categories: "park" in a name counts only as the last word; places no rule matches go to a new "other attractions" category instead of being unplannable.
- `itinerary/hours.py`, a parser for Wikivoyage hours text that returns "unknown" instead of guessing (66 of 141 texts are read). Checking the parsed output by hand caught two parser mistakes before commit: "T-Sun" read as Sunday only (one-letter days are now unknown) and "Thu to 8PM" ignored (now moves Thursday's closing time).
- Opening windows in all three planners (wait for opening, finish before closing), with an argument for why the dominance prune and the bound stay valid, and brute-force checks with windows.
- "Visit the start place first" and "best value per minute" candidate selection, in the planner and the app.
- I rebuilt the walking and driving matrices with my key and pushed them. Looking at the new matrices showed a maximum walking time of 48 days: Black Ensemble Theater is listed at latitude 1.96 instead of 41.96. Places more than 60 km from the city's median point are now kept out of planning. My driving matrix was built just before the 8-minute parking overhead was added to the code, so the overhead was added to its routed cells afterwards.
- Experiments 4 (hours) and 5 (selection), 7 more mutants (31/31 caught), 139 tests, SPEC/README updated.

**Kept / changed / why:** I kept all four changes. In the Explore tab I noticed that many places showed "unknown" opening hours and asked why. The Wikivoyage text either gives no hours or writes them in a way the parser cannot read safely, so I kept "unknown" rather than a guess.

## 2026-12-12 (evening) — Festivals in the trip's month

**Asked:** festivals were excluded from planning; if the trip date falls on a festival, a traveller would want to know. Claude pointed out the data limits (12 of 16 have no coordinates; dates like "late July or early August") and proposed listing them by month instead of planning them; I agreed.

**What came back:** `itinerary/festivals.py` reads months from the hours text or description and returns "unknown" when none is named (5 of 16). The sidebar's day-of-week picker became a date picker (weekday for hours, month for festivals) plus an "Ignore opening hours" switch. The Plan tab lists that month's festivals with links. 15 tests.

**Kept / changed / why:** I kept the festival list and changed two other things in the same session:

- The coordinate-typo limit. I asked whether a fixed 60 km limit would drop real outlying sights in a larger city. It is now relative: 5 x the 95th-percentile distance from the median point, at least 30 km (77 km for Chicago). A test checks the floor, a sprawling city, and that a few typos cannot stretch the limit.
- Visit times. I asked whether they could come from a more reliable source than hard-coded category defaults. Claude checked: Google's "people typically spend" is not in the Places API, only 3 of 268 Wikivoyage descriptions give a duration, and Wikidata has no such property. I decided to keep the category defaults and let the user set a visit time for any single place; the planner uses it instead of the default, and a sidebar button resets them.

## 2026-12-12 (evening and night) — Interface redesign from a traveller's point of view

**Asked:** start and finish times instead of start + hours; interest scores in steps of 0.5; walking-and-driving combined and public transit as ways to get around; the Compare planners tab is not for travellers, so put it on a separate page; rewrite "Advanced" without "k" and "candidates". Later that night: drop the separate "Start at" picker and choose the start with a tick box in the list of places; make the page look better.

**What came back:**

- Sidebar: start / finish time pickers (30-minute steps), interest sliders in 0.5 steps, "More options" in plain words ("How many places to choose from", "The closest to where I start" / "The most worthwhile, even if farther away").
- "Walk + taxi": per leg, the quicker of the walking and driving matrices. "Public transit": `itinerary/transit.py` builds a frequency-based network from the CTA GTFS timetable (weekday 10:00-16:00, expected wait = half the headway) and runs Dijkstra from each place; `build_transit_matrix.py` saves the result. Transit is used only when it saves 5+ minutes over walking. The itinerary table says how each leg is travelled.
- Building the transit network showed Graceland Cemetery 11.7 km from any stop: its Wikivoyage coordinates are in Lake Michigan. A new check flags listings far from the rest of their own district; it also caught Midway Park (placed in Austin instead of Hyde Park). 266 plannable places now; experiments rerun.
- Compare planners is a separate page "for graders" (`st.navigation`), so the travellers' page has Plan and Explore. The interface still has three ways to explore the data.
- Each place in "Places you don't want to miss" (next entry) has a "Start here" box, one at a time; the day starts at Millennium Park until one is ticked. A must-see start is the first stop; the old "Visit the start place first" switch is gone.
- The look takes Chicago's own colours (the flag's lake blue and star red) and the Archivo typeface. The day is drawn like an 'L' line diagram, one station per stop, each leg coloured by how it is travelled (dashed for walking, blue for transit, dark for taxi or car), with the map beside it and the full table folded away. The map now zooms to fit every stop. Checked by screenshots of both pages.

**Kept / changed / why:** I kept all of it. These changes came from trying to plan a day in the app myself: start time plus hours was awkward, whole-point interest scores were too coarse, there was no way to mix walking with a taxi or to take the train or bus, and I could not understand the "Advanced" options. I asked what Compare planners was for; once I understood it compares the algorithms for graders, I asked for it to move to its own page so the traveller page stays simple. Choosing the start in a separate box was an extra step, so I asked to pick it with a tick in the same list as the must-see places. The Chicago colours and the 'L'-line route were Claude's design.

## 2026-12-12 (night) — Places you don't want to miss

**Asked:** a search box and a full drop-down list of attractions, so a user can add places they must visit, even without knowing the official name; for each, either an absolute priority or a specific score; and a visit time that is either the category default or their own.

**What came back:** `itinerary/search.py` ranks matches in tiers (exact, contained, word starts, similar spelling, mentioned in the description), so "wrigly field" finds Wrigley Field and "the Bean" finds Millennium Park. In the planner, must-see places get a bonus larger than all other value together, which makes the goal "as many must-see places as fit, then the most value" without changing the search algorithms; places that cannot be visited are named with the reason. Own scores replace the category weight for that place. A test checks the must-see rule against every feasible order on 20 random inputs. The graders' comparison ignores these personal picks.

**Kept / changed / why:** Kept. This was my feature request: a traveller often has a place they will not skip, and may not know its exact name. The choices were mine: each place can be "must see" or get its own score, and its visit time can stay the category default or be set by hand. At first I did not see the change in the app, until I pulled the new code and restarted Streamlit.
