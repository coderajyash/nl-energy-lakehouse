"""HTTP calls to the source APIs, with retries that survive short outages."""
import random
import time

import requests

CONNECT_TIMEOUT = 10   # seconds to open a connection; a dead host fails fast
READ_TIMEOUT = 60      # seconds to wait for the response body
BASE_BACKOFF = 15      # first wait between attempts, doubled each time
MAX_BACKOFF = 300


class SourceUnavailable(RuntimeError):
    """The source kept failing (network errors, timeouts or 5xx) after every retry."""


def backoff_seconds(attempt: int) -> float:
    """Exponential backoff with jitter: about 15, 30, 60, 120 s, capped at 300 s.

    Jitter (a random part) stops many clients retrying at exactly the same moment.
    """
    delay = min(MAX_BACKOFF, BASE_BACKOFF * 2 ** (attempt - 1))
    return delay / 2 + random.uniform(0, delay / 2)


def _retry_after(response) -> float:
    try:
        return float(response.headers.get("Retry-After", 60))
    except ValueError:      # Retry-After can also be an HTTP date; fall back to 60 s
        return 60.0


def fetch(url: str, params: dict, tries: int = 5) -> dict:
    """GET a JSON API. Retries transient failures, fails fast on client errors (4xx)."""
    last_error = "no attempt made"
    for attempt in range(1, tries + 1):
        try:
            r = requests.get(url, params=params, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
        except requests.RequestException as err:
            last_error = f"network error: {err.__class__.__name__}"
        else:
            if r.status_code == 429:
                wait = _retry_after(r)
                print(f"attempt {attempt}: rate limited, waiting {wait:.0f}s")
                time.sleep(wait)
                continue
            if r.status_code >= 500:
                last_error = f"HTTP {r.status_code}"
            else:
                r.raise_for_status()   # 4xx other than 429: retrying will not help
                return r.json()
        print(f"attempt {attempt}/{tries}: {last_error}")
        if attempt < tries:
            time.sleep(backoff_seconds(attempt))
    raise SourceUnavailable(f"gave up after {tries} tries ({last_error}): {url} {params}")
