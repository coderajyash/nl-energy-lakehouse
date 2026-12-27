"""Download prices, generation and weather and land them unchanged in Databricks.

What happens when something fails:
- re-fetches the last LOOKBACK_DAYS days on every run, so missed days fill themselves in
- validates every response before landing it
- keeps going when one call fails, and skips further calls to a source that is down
- writes a run log (landing/_runs/) with the outcome of every call
- exits with an error if anything failed, so the run still shows red
"""
import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta

from ingestion import energy_charts, open_meteo
from ingestion.http_client import SourceUnavailable
from ingestion.upload import upload_json
from ingestion.validate import validate_power, validate_price, validate_weather

PAUSE_SECONDS = 35    # stay under ~2 requests per minute per endpoint
LOOKBACK_DAYS = 3     # each daily run also re-fetches the 3 days before yesterday


def month_ranges(start: date, end: date):
    """Split a date range into calendar-month chunks: (first_day, last_day)."""
    s = start
    while s <= end:
        next_month = (s.replace(day=1) + timedelta(days=32)).replace(day=1)
        e = min(end, next_month - timedelta(days=1))
        yield s, e
        s = e + timedelta(days=1)


@dataclass
class RunLog:
    started_at: str
    window_start: str
    window_end: str
    trigger: str = os.environ.get("GITHUB_EVENT_NAME", "manual")
    github_run_id: str = os.environ.get("GITHUB_RUN_ID", "")
    calls: list = field(default_factory=list)
    finished_at: str = ""
    ok: bool = True


def now_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def land(log: RunLog, down: set, source: str, path: str, fetcher, validator, *args) -> None:
    """Fetch, validate and upload one file; record the outcome instead of crashing."""
    call = {"source": source, "path": path, "status": "ok", "rows": 0, "error": ""}
    if source in down:
        call.update(status="skipped", error="source marked down earlier in this run")
        log.ok = False
    else:
        try:
            payload = fetcher(*args)
            call["rows"] = validator(payload)
            upload_json(path, payload)
        except SourceUnavailable as err:
            down.add(source)          # circuit breaker: don't wait on it again this run
            call.update(status="failed", error=str(err))
            log.ok = False
        except Exception as err:  # noqa: BLE001 - any other failure is recorded, not fatal
            call.update(status="failed", error=f"{err.__class__.__name__}: {err}")
            log.ok = False
    print(f"{call['status'].upper():8} {path} {call['rows']} values {call['error']}")
    log.calls.append(call)


def ingest(start: date, end: date, w_start: date | None, w_end: date | None) -> RunLog:
    log = RunLog(started_at=now_utc(), window_start=str(start), window_end=str(end))
    down: set = set()
    for s, e in month_ranges(start, end):
        name = f"{s}_{e}.json"
        land(log, down, "energy-charts", f"price/{name}", energy_charts.get_price,
             validate_price, s, e)
        time.sleep(PAUSE_SECONDS)
        land(log, down, "energy-charts", f"power/{name}", energy_charts.get_power,
             validate_power, s, e)
        time.sleep(PAUSE_SECONDS)
    if w_start and w_end and w_start <= w_end:
        land(log, down, "open-meteo", f"weather/{w_start}_{w_end}.json",
             open_meteo.get_weather, validate_weather, w_start, w_end)
    log.finished_at = now_utc()
    return log


def write_run_log(log: RunLog) -> None:
    """Best effort: a failing run log must not hide the real result."""
    stamp = log.started_at.replace(":", "").replace("+0000", "Z")
    try:
        upload_json(f"_runs/{stamp}.json", asdict(log))
    except Exception as err:  # noqa: BLE001 - the run log is best effort
        print(f"could not write run log: {err}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", help=f"YYYY-MM-DD; default {LOOKBACK_DAYS + 1} days ago")
    parser.add_argument("--end", help="YYYY-MM-DD; default tomorrow")
    args = parser.parse_args()

    today = datetime.now(UTC).date()
    start = (date.fromisoformat(args.start) if args.start
             else today - timedelta(days=LOOKBACK_DAYS + 1))
    end = date.fromisoformat(args.end) if args.end else today + timedelta(days=1)
    # The weather archive runs about five days behind, so stop there.
    w_start = start if args.start else today - timedelta(days=10)
    w_end = min(end, today - timedelta(days=5))

    log = ingest(start, end, w_start, w_end)
    write_run_log(log)
    print(json.dumps({"ok": log.ok, "calls": len(log.calls)}))
    if not log.ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
