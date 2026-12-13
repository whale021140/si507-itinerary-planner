import io
import urllib.error
from pathlib import Path

import pytest

from itinerary import http
from itinerary.http import CachedFetcher, http_get
from itinerary.models import Attraction
from itinerary.wikidata import EntityInfo, enrich, fetch_info, parse_point, parse_sparql, sparql_url

FIX = Path(__file__).parent / "fixtures"


# ---------------------------------------------------------------- Wikidata

def test_parse_point_swaps_to_lat_lon():
    assert parse_point("Point(-87.6316 41.8785)") == (41.8785, -87.6316)
    assert parse_point("Point(200 41)") is None
    assert parse_point("garbage") is None


def test_real_sparql_response():
    info = parse_sparql((FIX / "sparql_sample.json").read_text())
    assert info["Q239303"].types == ("art museum", "educational institution", "nonprofit organization")
    assert info["Q965251"].coord == (41.8785, -87.6316)


def test_fetch_info_batches_and_deduplicates_ids():
    urls = []

    def fake(url):
        urls.append(url)
        return '{"results": {"bindings": []}}'

    fetch_info(["Q1", "Q2", "Q3", "Q2", "Q4", "Q5"], fake, batch=2)
    assert len(urls) == 3  # 5 unique ids in batches of 2
    assert "wd%3AQ1+wd%3AQ2" in urls[0]


def test_enrich_fills_missing_coords_only():
    a = Attraction(name="A", kind="see", district="D", wikidata="Q1", lat=1.0, lon=2.0)
    b = Attraction(name="B", kind="see", district="D", wikidata="Q2")
    c = Attraction(name="C", kind="see", district="D")
    info = {"Q1": EntityInfo(("museum",), (9.0, 9.0)), "Q2": EntityInfo(("park",), (3.0, 4.0))}
    ea, eb, ec = enrich([a, b, c], info)
    assert (ea.lat, ea.lon, ea.types) == (1.0, 2.0, ("museum",))  # Wikivoyage coordinates kept
    assert (eb.lat, eb.lon) == (3.0, 4.0)
    assert ec == c


def test_sparql_url_contains_all_ids():
    assert all(f"wd%3A{q}" in sparql_url(["Q1", "Q22"]) for q in ("Q1", "Q22"))


# ---------------------------------------------------------------- HTTP retries and cache

class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _http_error(code, retry_after=None):
    headers = {"Retry-After": retry_after} if retry_after else {}
    return urllib.error.HTTPError("u", code, "err", headers, None)


def test_retries_429_using_retry_after(monkeypatch):
    calls, sleeps = [], []

    def fake_urlopen(req, timeout):
        calls.append(req)
        if len(calls) < 3:
            raise _http_error(429, "7")
        return FakeResponse(b"ok")

    monkeypatch.setattr(http.urllib.request, "urlopen", fake_urlopen)
    assert http_get("https://x", sleep=sleeps.append) == "ok"
    assert sleeps == [7.0, 7.0]


def test_gives_up_after_retries_and_does_not_retry_404(monkeypatch):
    monkeypatch.setattr(http.urllib.request, "urlopen", lambda req, timeout: (_ for _ in ()).throw(_http_error(503)))
    with pytest.raises(urllib.error.HTTPError):
        http_get("https://x", retries=2, sleep=lambda s: None)
    n = []

    def not_found(req, timeout):
        n.append(1)
        raise _http_error(404)

    monkeypatch.setattr(http.urllib.request, "urlopen", not_found)
    with pytest.raises(urllib.error.HTTPError):
        http_get("https://x", sleep=lambda s: None)
    assert len(n) == 1


def test_user_agent_contact_comes_from_environment(monkeypatch):
    monkeypatch.delenv("ITINERARY_CONTACT", raising=False)
    assert http.user_agent() == http.BASE_USER_AGENT
    monkeypatch.setenv("ITINERARY_CONTACT", "someone-at-example")
    assert http.user_agent().endswith("; someone-at-example)")


def test_cache_serves_second_call_and_offline(tmp_path):
    calls = []
    fetch = CachedFetcher(tmp_path, inner=lambda url: calls.append(url) or "body")
    assert fetch("u1") == "body" and fetch("u1") == "body"
    assert calls == ["u1"] and fetch.network_calls == 1 and fetch.cache_hits == 1
    offline = CachedFetcher(tmp_path, inner=lambda url: pytest.fail("network used"), offline=True)
    assert offline("u1") == "body"
    with pytest.raises(FileNotFoundError):
        offline("u2")
