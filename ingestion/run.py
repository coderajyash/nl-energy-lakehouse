import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock

import requests

from ingestion import energy_charts, open_meteo, pauses, smard
from ingestion.http_client import SourceUnavailable
from ingestion.outages import Outages
from ingestion.report import publish_report
from ingestion.upload import read_json, read_latest_json, upload_json
from ingestion.validate import (
    InvalidPayload,
    validate_power,
    validate_price,
    validate_smard,
    validate_weather,
)

PAUSE_SECONDS = 35
LOOKBACK_DAYS = 3
WEATHER_DELAY_DAYS = 5
RUN_BUDGET_SECONDS = 30 * 60
PRICES_PUBLISHED_AT = clock(13, 0)
PRICE_SOURCE = "energy-charts-price"
POWER_SOURCE = "energy-charts-power"
BACKUP_PRICE_SOURCE = "smard"
WEATHER_SOURCE = "open-meteo"
PAUSE_FILE = "_state/outages.json"


@dataclass
class RunLog:
    started_at: str
    window_start: str
    window_end: str
    trigger: str = os.environ.get("GITHUB_EVENT_NAME", "manual")
    github_run_id: str = os.environ.get("GITHUB_RUN_ID", "")
    calls: list = field(default_factory=list)
    missing_price_days: list = field(default_factory=list)
    paused_sources: list = field(default_factory=list)
    finished_at: str = ""
    status: str = "ok"
    ok: bool = True
    complete: bool = True


def now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def market_now() -> datetime:
    return datetime.now(smard.MARKET_TZ)


def market_today() -> date:
    return market_now().date()


def last_published_day(now: datetime) -> date:
    return now.date() + timedelta(days=1 if now.time() >= PRICES_PUBLISHED_AT else 0)


def days_between(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def download_order(start: date, end: date, today: date) -> list[date]:
    newest_first = reversed(days_between(start, end))
    return sorted(newest_first, key=lambda day: day > today)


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


def land(log: RunLog, outages: Outages, source: str, path: str, fetcher, validator, *args,
         may_be_empty: bool = False) -> dict | None:
    if reason := outages.reason_to_skip(source):
        record(log, source, path, "skipped", error=reason)
        return None
    try:
        payload = fetcher(*args)
        outages.answered(source)
        rows = validator(payload)
        outages.delivered.add(source)
        upload_json(path, payload)
    except SourceUnavailable as err:
        outages.failed(source)
        record(log, source, path, "failed", error=str(err))
        return None
    except Exception as err:
        status = "pending" if may_be_empty and is_no_data(err) else "failed"
        if status == "failed" and isinstance(err, InvalidPayload | requests.RequestException):
            outages.refused.add(source)
        record(log, source, path, status, error=f"{err.__class__.__name__}: {err}")
        return None
    record(log, source, path, "ok", rows)
    return payload


def land_smard_prices(log: RunLog, outages: Outages, start: date, end: date) -> set[int]:
    try:
        weeks = smard.get_week_starts(start, end)
    except Exception as err:
        outages.refused.add(BACKUP_PRICE_SOURCE)
        record(log, BACKUP_PRICE_SOURCE, "price_smard/index", "failed",
               error=f"{err.__class__.__name__}: {err}")
        return set()
    hours: set[int] = set()
    for week in weeks:
        payload = land(log, outages, BACKUP_PRICE_SOURCE, f"price_smard/{week}.json",
                       smard.get_week, validate_smard, week)
        if payload:
            hours |= {ms // 3_600_000 for ms, price in payload["series"] if price is not None}
    return hours


def pause(outages: Outages, source: str) -> None:
    if not outages.reason_to_skip(source):
        time.sleep(PAUSE_SECONDS)


def land_energy_charts(log: RunLog, outages: Outages, starts: dict[str, date], end: date,
                       today: date) -> set[int]:
    hours: set[int] = set()
    price_start = starts.get(PRICE_SOURCE, date.max)
    power_start = starts.get(POWER_SOURCE, date.max)
    for day in download_order(min(price_start, power_start), end, today):
        name = f"{day}_{day}.json"
        if day >= price_start:
            payload = land(log, outages, PRICE_SOURCE, f"price/{name}", energy_charts.get_price,
                           validate_price, day, day, may_be_empty=day > today)
            if payload:
                hours |= {ts // 3600 for ts, price
                          in zip(payload["unix_seconds"], payload["price"], strict=True)
                          if price is not None}
            pause(outages, PRICE_SOURCE)
        if power_start <= day <= today:
            land(log, outages, POWER_SOURCE, f"power/{name}", energy_charts.get_power,
                 validate_power, day, day, may_be_empty=day == today)
            pause(outages, POWER_SOURCE)
    return hours


def ingest(start: date, end: date, w_start: date | None, w_end: date | None,
           outages: Outages | None = None, paused: dict[str, str] | None = None,
           catch_up: dict[str, int] | None = None) -> RunLog:
    outages = outages or Outages(RUN_BUDGET_SECONDS)
    paused, catch_up = paused or {}, catch_up or {}
    today = market_today()
    log = RunLog(started_at=now_utc(), window_start=str(start), window_end=str(end))
    for source, reason in paused.items():
        record(log, source, source, "paused", error=reason)

    starts = {source: min(start, today - timedelta(days=catch_up.get(source, 0)))
              for source in (BACKUP_PRICE_SOURCE, PRICE_SOURCE, POWER_SOURCE)
              if source not in paused}
    price_hours: set[int] = set()
    if BACKUP_PRICE_SOURCE in starts:
        price_hours |= land_smard_prices(log, outages, starts[BACKUP_PRICE_SOURCE], end)
    if WEATHER_SOURCE in catch_up and w_start:
        w_start = min(w_start, today - timedelta(days=catch_up[WEATHER_SOURCE]
                                                 + WEATHER_DELAY_DAYS))
    if WEATHER_SOURCE not in paused and w_start and w_end and w_start <= w_end:
        land(log, outages, WEATHER_SOURCE, f"weather/{w_start}_{w_end}.json",
             open_meteo.get_weather, validate_weather, w_start, w_end)
    price_hours |= land_energy_charts(log, outages, starts, end, today)

    without_prices = [d for d in days_between(start, end) if not hours_of_day(d) <= price_hours]
    log.missing_price_days = [str(d) for d in without_prices if d <= today]
    prices_paused = {PRICE_SOURCE, BACKUP_PRICE_SOURCE} <= paused.keys()
    all_ok = all(c["status"] in ("ok", "paused") for c in log.calls)
    if log.missing_price_days:
        log.status = "paused" if prices_paused else "failed"
    elif any(c["status"] in ("failed", "skipped", "paused") for c in log.calls):
        log.status = "degraded"
    log.ok = log.status != "failed"
    log.complete = all_ok and (prices_paused or not without_prices)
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
    return bool(last and last.get("complete") and last.get("window_end", "") >= str(window_end))


def load_known_outages() -> dict[str, pauses.Outage] | None:
    try:
        return pauses.from_json(read_json(PAUSE_FILE))
    except Exception as err:
        print(f"could not read {PAUSE_FILE}, running without pauses: {err}")
        return None


def save_known_outages(known: dict[str, pauses.Outage]) -> None:
    try:
        upload_json(PAUSE_FILE, pauses.to_json(known))
    except Exception as err:
        print(f"could not write {PAUSE_FILE}: {err}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", type=date.fromisoformat)
    parser.add_argument("--end", type=date.fromisoformat)
    parser.add_argument("--scheduled", action="store_true")
    args = parser.parse_args()

    now = market_now()
    today = now.date()
    start = args.start or today - timedelta(days=LOOKBACK_DAYS + 1)
    end = args.end or last_published_day(now)
    w_start = args.start or today - timedelta(days=10)
    w_end = min(end, today - timedelta(days=WEATHER_DELAY_DAYS))

    if args.scheduled and already_complete(end):
        print("today's data is already complete, nothing to do")
        return

    saved = load_known_outages()
    known = saved or {}
    chosen_dates = bool(args.start or args.end)
    outages = Outages(RUN_BUDGET_SECONDS)
    log = ingest(start, end, w_start, w_end, outages,
                 paused=pauses.waiting(known, today) if args.scheduled else {},
                 catch_up={} if chosen_dates else pauses.days_to_catch_up(known, today))

    newly_paused = []
    if saved is not None and not chosen_dates:
        known, newly_paused = pauses.update(known, outages.delivered, outages.refused, today)
        save_known_outages(known)
    log.paused_sources = pauses.on_hold(known)
    write_run_log(log)
    publish_report([log])
    for source in newly_paused:
        print(f"::error title={source} paused::no data since {known[source].first_failed}, "
              f"next check {known[source].next_check}")
    print(json.dumps({"status": log.status, "calls": len(log.calls),
                      "paused": log.paused_sources}))
    if newly_paused or not log.ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
