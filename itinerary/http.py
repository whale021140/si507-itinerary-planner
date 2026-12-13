"""HTTP with an on-disk cache and polite retries.

Wikimedia asks API clients to send a descriptive User-Agent with contact
information. Set it yourself, outside the code:

    export ITINERARY_CONTACT="your-email-or-url"

Every response is cached under data/cache/<sha1(url)>.json, so a second run
does not touch the network and works offline.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

BASE_USER_AGENT = "si507-itinerary-planner/0.1 (student course project)"

# url -> response body as text
Fetcher = Callable[[str], str]


def user_agent() -> str:
    contact = os.environ.get("ITINERARY_CONTACT", "").strip()
    return f"{BASE_USER_AGENT[:-1]}; {contact})" if contact else BASE_USER_AGENT


def http_get(url: str, retries: int = 5, timeout: float = 60.0,
             headers: Optional[dict] = None, sleep=time.sleep) -> str:
    """GET a URL and return the body. Retries on 429 and 5xx, honoring Retry-After (capped at 60 s)."""
    hdrs = {"User-Agent": user_agent(), "Accept": "application/json"}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, headers=hdrs)
    for attempt in range(retries + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            if (e.code == 429 or e.code >= 500) and attempt < retries:
                wait = e.headers.get("Retry-After") if e.headers else None
                try:
                    delay = min(60.0, float(wait)) if wait else 5.0 * (attempt + 1)
                except ValueError:
                    delay = 5.0 * (attempt + 1)
                sleep(delay)
                continue
            raise
    raise RuntimeError("unreachable")


@dataclass
class CachedFetcher:
    """Wraps a Fetcher with a cache. offline=True turns a cache miss into an error."""

    cache_dir: Path
    inner: Fetcher = http_get
    offline: bool = False
    network_calls: int = 0
    cache_hits: int = 0

    def __post_init__(self) -> None:
        self.cache_dir = Path(self.cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _path(self, url: str) -> Path:
        return self.cache_dir / (hashlib.sha1(url.encode("utf-8")).hexdigest() + ".json")

    def __call__(self, url: str) -> str:
        path = self._path(url)
        if path.exists():
            self.cache_hits += 1
            return json.loads(path.read_text(encoding="utf-8"))["body"]
        if self.offline:
            raise FileNotFoundError(f"offline mode and not cached: {url}")
        body = self.inner(url)
        self.network_calls += 1
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"url": url, "body": body}), encoding="utf-8")
        tmp.replace(path)
        return body
