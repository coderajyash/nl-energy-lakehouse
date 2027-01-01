import random
import time

import requests

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 60
BASE_BACKOFF = 15
MAX_BACKOFF = 300
MAX_RATE_LIMIT_WAIT = 120


class SourceUnavailable(RuntimeError):
    pass


def backoff_seconds(attempt: int) -> float:
    delay = min(MAX_BACKOFF, BASE_BACKOFF * 2 ** (attempt - 1))
    return delay / 2 + random.uniform(0, delay / 2)


def rate_limit_wait(response) -> float:
    try:
        wait = float(response.headers.get("Retry-After", 60))
    except ValueError:
        wait = 60.0
    return max(0.0, min(wait, MAX_RATE_LIMIT_WAIT))


def fetch(url: str, params: dict, tries: int = 5) -> dict:
    last_error = "no attempt made"
    for attempt in range(1, tries + 1):
        wait = backoff_seconds(attempt)
        try:
            r = requests.get(url, params=params, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT))
        except requests.RequestException as err:
            last_error = f"network error: {err.__class__.__name__}"
        else:
            if r.status_code == 429:
                last_error = "HTTP 429"
                wait = rate_limit_wait(r)
            elif r.status_code >= 500:
                last_error = f"HTTP {r.status_code}"
            else:
                r.raise_for_status()
                try:
                    return r.json()
                except ValueError:
                    last_error = "response is not valid JSON"
        print(f"attempt {attempt}/{tries}: {last_error}")
        if attempt < tries:
            time.sleep(wait)
    raise SourceUnavailable(f"gave up after {tries} tries ({last_error}): {url} {params}")
