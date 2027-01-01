import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta

import requests

from ingestion import energy_charts, open_meteo, smard
from ingestion.http_client import SourceUnavailable
from ingestion.report import publish_report
from ingestion.upload import read_latest_json, upload_json
from ingestion.validate import (
    InvalidPayload,
    validate_power,
    validate_price,
    validate_smard,
    validate_weather,
)

PAUSE_SECONDS = 35
LOOKBACK_DAYS = 3


@dataclass
class RunLog:
    started_at: str
    window_start: str
    window_end: str
    trigger: str = os.environ.get("GITHUB_EVENT_NAME", "manual")
    github_run_id: str = os.environ.get("GITHUB_RUN_ID", "")
    calls: list = field(default_factory=list)
    missing_price_days: list = field(default_factory=list)
    finished_at: str = ""
    status: str = "ok"
    ok: bool = True
    complete: bool = True


def now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def market_today() -> date:
    return datetime.now(smard.MARKET_TZ).date()


def days_between(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def hours_of_day(day: date) -> set[int]:
    first = smard.midnight_ms(day) // 3_600_000
    last = smard.midnight_ms(day + timedelta(days=1)) // 3_600_000
    return set(range(first, last))


def is_no_data(err: Exception) -> bool:
    if isinstance(err, InvalidPayload):
        return True
    return (isinstance(err, requests.HTTPError) and err.response is not None
            and err.response.status_code == 404)


def record(log: RunLog, source: str, path: str, status: str, rows: int = 0,
           error: str = "") -> None:
    print(f"{status.upper():8} {path} {rows} values {error}")
    log.calls.append({"source": source, "path": path, "status": status,
                      "rows": rows, "error": error})


def land(log: RunLog, down: set, source: str, path: str, fetcher, validator, *args,
         may_be_empty: bool = False) -> dict | None:
    if source in down:
        record(log, source, path, "skipped", error="source marked down earlier in this run")
        return None
    try:
        payload = fetcher(*args)
        rows = validator(payload)
        upload_json(path, payload)
    except SourceUnavailable as err:
        down.add(source)
        record(log, source, path, "failed", error=str(err))
        return None
    except Exception as err:
        status = "pending" if may_be_empty and is_no_data(err) else "failed"
        record(log, source, path, status, error=f"{err.__class__.__name__}: {err}")
        return None
    record(log, source, path, "ok", rows)
    return payload


def land_smard_prices(log: RunLog, down: set, start: date, end: date) -> set[int]:
    try:
        weeks = smard.get_week_starts(start, end)
    except Exception as err:
        down.add("smard")
        record(log, "smard", "price_smard/index", "failed",
               error=f"{err.__class__.__name__}: {err}")
        return set()
    hours: set[int] = set()
    for week in weeks:
        payload = land(log, down, "smard", f"price_smard/{week}.json",
                       smard.get_week, validate_smard, week)
        if payload:
            hours |= {ms // 3_600_000 for ms, price in payload["series"] if price is not None}
    return hours


def pause(down: set) -> None:
    if "energy-charts" not in down:
        time.sleep(PAUSE_SECONDS)


def land_energy_charts(log: RunLog, down: set, start: date, end: date, today: date) -> set[int]:
    hours: set[int] = set()
    for day in reversed(days_between(start, end)):
        name = f"{day}_{day}.json"
        payload = land(log, down, "energy-charts", f"price/{name}", energy_charts.get_price,
                       validate_price, day, day, may_be_empty=day > today)
        if payload:
            hours |= {ts // 3600 for ts, price
                      in zip(payload["unix_seconds"], payload["price"], strict=True)
                      if price is not None}
        pause(down)
        if day <= today:
            land(log, down, "energy-charts", f"power/{name}", energy_charts.get_power,
                 validate_power, day, day, may_be_empty=day == today)
            pause(down)
    return hours


def ingest(start: date, end: date, w_start: date | None, w_end: date | None,
           down: set | None = None) -> RunLog:
    down = set() if down is None else down
    today = market_today()
    log = RunLog(started_at=now_utc(), window_start=str(start), window_end=str(end))

    price_hours = land_smard_prices(log, down, start, end)
    if w_start and w_end and w_start <= w_end:
        land(log, down, "open-meteo", f"weather/{w_start}_{w_end}.json",
             open_meteo.get_weather, validate_weather, w_start, w_end)
    price_hours |= land_energy_charts(log, down, start, end, today)

    without_prices = [d for d in days_between(start, end) if not hours_of_day(d) <= price_hours]
    log.missing_price_days = [str(d) for d in without_prices if d <= today]
    all_ok = all(c["status"] == "ok" for c in log.calls)
    if log.missing_price_days:
        log.status = "failed"
    elif any(c["status"] in ("failed", "skipped") for c in log.calls):
        log.status = "degraded"
    log.ok = log.status != "failed"
    log.complete = all_ok and not without_prices
    log.finished_at = now_utc()
    return log


def write_run_log(log: RunLog) -> None:
    stamp = log.started_at.replace(":", "").replace("+0000", "Z")
    try:
        upload_json(f"_runs/{stamp}.json", asdict(log))
    except Exception as err:
        print(f"could not write run log: {err}")


def already_complete(window_end: date) -> bool:
    try:
        last = read_latest_json("_runs")
    except Exception as err:
        print(f"could not read the last run log, running anyway: {err}")
        return False
    return bool(last and last.get("complete") and last.get("window_end") == str(window_end))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--if-incomplete", action="store_true")
    args = parser.parse_args()

    today = market_today()
    start = args.start or today - timedelta(days=LOOKBACK_DAYS + 1)
    end = args.end or today + timedelta(days=1)
    w_start = args.start or today - timedelta(days=10)
    w_end = min(end, today - timedelta(days=5))

    if args.if_incomplete and already_complete(end):
        print("today's data is already complete, nothing to do")
        return

    log = ingest(start, end, w_start, w_end)
    write_run_log(log)
    publish_report([log])
    print(json.dumps({"status": log.status, "calls": len(log.calls)}))
    if not log.ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
