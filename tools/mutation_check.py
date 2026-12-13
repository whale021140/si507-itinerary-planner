"""Check that the test suite catches deliberate bugs (mutants).

Each mutant copies the repo to a temp folder, makes one small edit, and runs pytest.
"SURVIVED" means the tests cannot tell that bug from correct code.

    python tools/mutation_check.py
"""

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

MUTANTS = [
    ("itinerary/wikivoyage.py", "        if kind is None:\n            continue", "        if kind is None:\n            kind = \"see\"",
     "keep eat/sleep/buy listings"),
    ("itinerary/wikivoyage.py", "            section = _clean(str(node.title))", "            pass", "ignore section headings"),
    ("itinerary/wikivoyage.py", "        if lat is None or lon is None:", "        if lat is None and lon is None:",
     "keep half a coordinate pair"),
    ("itinerary/wikivoyage.py", "    return titles or [city]", "    return titles", "no fallback to the city page"),
    ("itinerary/wikivoyage.py",
     "            if not (a.wikidata and entries[cand].wikidata and entries[cand].wikidata != a.wikidata):\n                idx = cand",
     "            idx = cand", "merge same name with different ids"),
    ("itinerary/wikivoyage.py", "                if not getattr(first, f) and getattr(a, f):",
     "                if getattr(a, f):", "later listing overwrites fields"),
    ("itinerary/wikivoyage.py", "            by_qid.setdefault(current.wikidata, idx)", "            pass",
     "forget ids learned in a merge"),
    ("itinerary/models.py", '    text = re.sub(r"^the\\s+", "", text.strip().lower())', "    text = text.strip().lower()",
     "keep leading 'the' in names"),
    ("itinerary/wikidata.py", "    lon, lat = float(m.group(1)), float(m.group(2))",
     "    lat, lon = float(m.group(1)), float(m.group(2))", "read WKT point as lat lon"),
    ("itinerary/wikidata.py", "        if not a.has_coords and e.coord:", "        if e.coord:",
     "Wikidata overwrites Wikivoyage coordinates"),
    ("itinerary/http.py", "                    delay = min(60.0, float(wait)) if wait else 5.0 * (attempt + 1)",
     "                    delay = 5.0 * (attempt + 1)", "ignore Retry-After"),
    ("itinerary/http.py", "            if (e.code == 429 or e.code >= 500) and attempt < retries:",
     "            if attempt < retries:", "retry every HTTP error"),
    ("itinerary/http.py", "        if self.offline:\n            raise", "        if False:\n            raise",
     "offline mode uses the network"),
    # ---- planners (the DS&A core)
    ("itinerary/planner.py", "        if t > problem.budget + EPS:\n            return None",
     "        if t > problem.budget + 30:\n            return None", "evaluate allows 30 min over budget"),
    ("itinerary/planner.py", "    if finish > problem.budget + EPS:\n        return None",
     "    if begin > problem.budget + EPS:\n        return None", "fit check ignores visit time"),
    ("itinerary/planner.py", "        if bound < best_score - EPS or (bound <= best_score + EPS and t >= best_time - EPS):",
     "        if bound <= best_score + EPS:", "bound prunes ties that could save time"),
    ("itinerary/planner.py", "    cost = {c.id: c.visit + min_in[c.id] for c in cands}",
     "    cost = {c.id: c.visit + 2 * min_in[c.id] + 30 for c in cands}", "bound uses too-high costs (unsafe)"),
    ("itinerary/planner.py", "        if prev is not None and t >= prev - EPS:",
     "        if prev is not None:", "dominance ignores arrival time"),
    ("itinerary/planner.py", "            key = (c.score / added, -added, _neg_str(c.id))",
     "            key = (c.score / c.visit, -added, _neg_str(c.id))", "greedy ratio ignores travel time"),
    ("itinerary/planner.py", "        if score > best_score + EPS or (abs(score - best_score) <= EPS and t < best_time - EPS):",
     "        if score > best_score + EPS:", "backtracking ignores time on ties"),
    ("itinerary/planner.py", "        for perm in itertools.permutations(cands, r):",
     "        for perm in itertools.combinations(cands, r):", "brute force tries one order per subset"),
    ("itinerary/catalog.py", "            pool.sort(key=lambda t: (t[0], -t[2].score, t[2].id))",
     "            pool.sort(key=lambda t: (-t[2].score, t[0], t[2].id))", "candidate filter keeps best, not nearest"),
    ("itinerary/catalog.py", "            pool.sort(key=lambda t: (-t[1], t[0], t[2].id))",
     "            pool.sort(key=lambda t: (t[0], -t[1], t[2].id))", "value-per-minute selection keeps nearest"),
    ("itinerary/catalog.py", "        if w is None:\n            return None\n        return tuple(",
     "        if not w:\n            return None\n        return tuple(", "closed days treated as unknown (open)"),
    # ---- opening hours
    ("itinerary/planner.py", "        s = max(arrive, o)", "        s = arrive", "visits start before opening"),
    ("itinerary/planner.py", "        if s + c.visit <= cl + EPS:", "        if s <= cl + EPS:", "visits run past closing"),
    ("itinerary/planner.py", "    leave = s + sv.visit", "    leave = s", "start-as-stop takes no time"),
    ("itinerary/hours.py", "            week[d] = list(ranges)", "            week.setdefault(d, list(ranges))",
     "earlier day mention wins"),
    ("itinerary/hours.py", "            closed.update(_days_in(segment))", "            pass", "'closed Mon' ignored"),
    ("itinerary/travel.py", "        locations = [[p[2], p[1]] for p in places]  # ORS wants [lon, lat]",
     "        locations = [[p[1], p[2]] for p in places]", "ORS gets lat,lon instead of lon,lat"),
    ("itinerary/interests.py", "    if categories & UNPLANNABLE:\n        return 0.0", "    pass",
     "events become plannable"),
]


def main() -> int:
    # The unmutated copy must pass first; otherwise every mutant would look "caught".
    with tempfile.TemporaryDirectory() as tmp:
        dst = Path(tmp) / "repo"
        shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns(".git", "__pycache__", ".venv", "cache"))
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                           cwd=dst, capture_output=True, text=True)
        if r.returncode != 0:
            print("The unmutated test suite fails in a clean copy; fix that first.\n" + r.stdout[-2000:])
            return 1
    caught = 0
    for rel_path, old, new, name in MUTANTS:
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / "repo"
            shutil.copytree(ROOT, dst, ignore=shutil.ignore_patterns(".git", "__pycache__", ".venv", "cache"))
            target = dst / rel_path
            text = target.read_text(encoding="utf-8")
            if old not in text:
                print(f"{name:42s} -> STALE (code changed; update this mutant)")
                continue
            target.write_text(text.replace(old, new, 1), encoding="utf-8")
            r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"],
                               cwd=dst, capture_output=True, text=True)
            ok = r.returncode != 0
            caught += ok
            print(f"{name:42s} -> {'CAUGHT' if ok else 'SURVIVED'}")
    print(f"\n{caught}/{len(MUTANTS)} mutants caught")
    return 0


if __name__ == "__main__":
    sys.exit(main())
