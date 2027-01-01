from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ingestion.http_client import fetch

BASE = "https://www.smard.de/app/chart_data"
SERIES = "256"
REGION = "DE"
RESOLUTION = "quarterhour"
MARKET_TZ = ZoneInfo("Europe/Amsterdam")


def midnight_ms(day: date) -> int:
    return int(datetime.combine(day, time.min, tzinfo=MARKET_TZ).timestamp()) * 1000


def get_week_starts(start: date, end: date) -> list[int]:
    index = fetch(f"{BASE}/{SERIES}/{REGION}/index_{RESOLUTION}.json", {})
    stamps = sorted(index["timestamps"])
    window_start, window_end = midnight_ms(start), midnight_ms(end + timedelta(days=1))
    next_stamps = [*stamps[1:], float("inf")]
    return [s for s, following in zip(stamps, next_stamps, strict=True)
            if s < window_end and following > window_start]


def get_week(stamp: int) -> dict:
    name = f"{SERIES}_{REGION}_{RESOLUTION}_{stamp}.json"
    return fetch(f"{BASE}/{SERIES}/{REGION}/{name}", {})
