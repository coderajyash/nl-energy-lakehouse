from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from ingestion import backfill_gaps, run, smard
from ingestion.backfill_gaps import to_ranges
from ingestion.http_client import SourceUnavailable
from ingestion.outages import Outages
from ingestion.report import publish_report
from ingestion.validate import (
    InvalidPayload,
    validate_power,
    validate_price,
    validate_smard,
)
from ops import trigger_job, watchdog

TODAY = date(2026, 12, 30)
TOMORROW = TODAY + timedelta(days=1)
START = TODAY - timedelta(days=2)
NOW = datetime(2026, 12, 30, 17, 0, tzinfo=UTC)


def unavailable(*args):
    raise SourceUnavailable("HTTP 504")


def quarters(day):
    first = smard.midnight_ms(day) // 1000
    last = smard.midnight_ms(day + timedelta(days=1)) // 1000
    return list(range(first, last, 900))


def price_payload(start, end):
    ts = quarters(start)
    return {"unix_seconds": ts, "price": [50.0] * len(ts)}


def power_payload(start, end):
    ts = quarters(start)
    return {"unix_seconds": ts, "production_types": [{"name": "Load", "data": [9000.0] * len(ts)}]}


def smard_payload(published_until):
    days = run.days_between(date(2026, 12, 28), date(2027, 1, 3))
    return {"series": [[ts * 1000, 50.0 if day <= published_until else None]
                       for day in days for ts in quarters(day)]}


@pytest.fixture
def uploads(monkeypatch):
    stored = {}
    hourly = {"time": ["2026-12-20T00:00"], "temperature_2m": [5.0],
              "wind_speed_10m": [10.0], "shortwave_radiation": [0.0]}
    monkeypatch.setattr(run.time, "sleep", lambda s: None)
    monkeypatch.setattr(run, "market_today", lambda: TODAY)
    monkeypatch.setattr(run, "upload_json", stored.__setitem__)
    monkeypatch.setattr(run.energy_charts, "get_price", price_payload)
    monkeypatch.setattr(run.energy_charts, "get_power", power_payload)
    monkeypatch.setattr(run.open_meteo, "get_weather", lambda *a: {"hourly": hourly})
    monkeypatch.setattr(run.smard, "get_week_starts",
                        lambda s, e: [smard.midnight_ms(date(2026, 12, 28))])
    monkeypatch.setattr(run.smard, "get_week", lambda week: smard_payload(TOMORROW))
    return stored


def ingest():
    return run.ingest(START, TOMORROW, date(2026, 12, 20), date(2026, 12, 25))


def test_healthy_run_is_ok_and_complete(uploads):
    log = ingest()
    assert (log.status, log.ok, log.complete) == ("ok", True, True)
    assert "price/2026-12-30_2026-12-30.json" in uploads
    assert "power/2026-12-31_2026-12-31.json" not in uploads


def test_energy_charts_outage_is_degraded_because_smard_has_prices(uploads, monkeypatch):
    monkeypatch.setattr(run.energy_charts, "get_price", unavailable)
    monkeypatch.setattr(run.energy_charts, "get_power", unavailable)
    log = ingest()
    assert (log.status, log.ok, log.complete) == ("degraded", True, False)
    assert log.missing_price_days == []
    assert sorted(path.split("/")[0] for path in uploads) == ["price_smard", "weather"]


def test_smard_outage_is_degraded_because_energy_charts_has_prices(uploads, monkeypatch):
    monkeypatch.setattr(run.smard, "get_week_starts", unavailable)
    log = ingest()
    assert (log.status, log.ok) == ("degraded", True)


def test_outage_of_both_price_sources_fails(uploads, monkeypatch):
    monkeypatch.setattr(run.energy_charts, "get_price", unavailable)
    monkeypatch.setattr(run.smard, "get_week_starts", unavailable)
    log = ingest()
    assert (log.status, log.ok) == ("failed", False)
    assert log.missing_price_days == ["2026-12-28", "2026-12-29", "2026-12-30"]


def test_one_missing_hour_fails_when_no_source_has_it(uploads, monkeypatch):
    def with_gap(payload):
        payload["price"][:4] = [None] * 4
        return payload
    monkeypatch.setattr(run.energy_charts, "get_price", lambda s, e: with_gap(price_payload(s, e)))
    monkeypatch.setattr(run.smard, "get_week_starts", unavailable)
    assert ingest().status == "failed"


def test_unpublished_tomorrow_is_pending_not_failed(uploads, monkeypatch):
    monkeypatch.setattr(run.smard, "get_week", lambda week: smard_payload(TODAY))
    monkeypatch.setattr(run.energy_charts, "get_price", lambda s, e: (
        {"unix_seconds": [], "price": []} if s == TOMORROW else price_payload(s, e)))
    log = ingest()
    assert (log.status, log.ok, log.complete) == ("ok", True, False)
    assert "pending" in [c["status"] for c in log.calls]


def test_outage_on_tomorrow_does_not_block_published_days(uploads, monkeypatch):
    monkeypatch.setattr(run.smard, "get_week",
                        lambda week: smard_payload(TODAY - timedelta(days=1)))
    monkeypatch.setattr(run.energy_charts, "get_price", lambda s, e: (
        unavailable() if s == TOMORROW else price_payload(s, e)))
    log = ingest()
    assert (log.status, log.missing_price_days) == ("degraded", [])
    assert "power/2026-12-30_2026-12-30.json" in uploads


def test_power_outage_does_not_block_prices(uploads, monkeypatch):
    monkeypatch.setattr(run.smard, "get_week_starts", unavailable)
    monkeypatch.setattr(run.energy_charts, "get_power", unavailable)
    log = ingest()
    assert (log.status, log.missing_price_days) == ("degraded", [])
    assert sum(path.startswith("price/") for path in uploads) == 4


def test_one_broken_day_does_not_block_the_others(uploads, monkeypatch):
    monkeypatch.setattr(run.energy_charts, "get_price", lambda s, e: (
        unavailable() if s == TODAY else price_payload(s, e)))
    log = ingest()
    assert log.status == "degraded"
    assert sum(path.startswith("price/") for path in uploads) == 3


def test_endpoint_is_marked_down_after_two_failures_in_a_row(uploads, monkeypatch):
    calls = []

    def failing(start, end):
        calls.append(start)
        unavailable()
    monkeypatch.setattr(run.energy_charts, "get_price", failing)
    ingest()
    assert calls == [TODAY, TODAY - timedelta(days=1)]


def test_an_answer_resets_the_failure_count():
    outages = Outages(60)
    outages.failed("a")
    outages.answered("a")
    outages.failed("a")
    assert not outages.is_down("a")
    outages.failed("a")
    assert outages.is_down("a")
    assert not outages.is_down("b")


def test_nothing_new_is_downloaded_after_the_time_budget(uploads, monkeypatch):
    log = run.ingest(START, TOMORROW, date(2026, 12, 20), date(2026, 12, 25), Outages(-1))
    assert {c["status"] for c in log.calls} == {"skipped"}
    assert log.status == "failed"
    assert uploads == {}


@pytest.mark.parametrize(("hour", "expected"), [(1, TODAY), (12, TODAY), (13, TOMORROW)])
def test_tomorrow_is_only_requested_after_publication(hour, expected):
    now = datetime(2026, 12, 30, hour, 50, tzinfo=smard.MARKET_TZ)
    assert run.last_published_day(now) == expected


def test_failed_upload_is_reported_as_missing_prices(uploads, monkeypatch):
    def denied(path, payload):
        raise PermissionError("token expired")
    monkeypatch.setattr(run, "upload_json", denied)
    log = ingest()
    assert log.status == "failed"
    assert "token expired" in log.calls[0]["error"]


def test_second_daily_run_only_skips_a_complete_window(monkeypatch):
    last = {"complete": True, "window_end": "2026-12-31"}
    monkeypatch.setattr(run, "read_latest_json", lambda folder: last)
    assert run.already_complete(TOMORROW)
    assert run.already_complete(TODAY)
    assert not run.already_complete(TOMORROW + timedelta(days=1))
    last["complete"] = False
    assert not run.already_complete(TOMORROW)
    monkeypatch.setattr(run, "read_latest_json", unavailable)
    assert not run.already_complete(TOMORROW)


def test_clock_changes_have_23_and_25_hours():
    assert len(run.hours_of_day(date(2026, 3, 29))) == 23
    assert len(run.hours_of_day(date(2026, 10, 25))) == 25


def test_smard_weeks_cover_the_window(monkeypatch):
    weeks = [smard.midnight_ms(date(2026, 12, d)) for d in (14, 21, 28)]
    monkeypatch.setattr(smard, "fetch", lambda url, params: {"timestamps": weeks})
    assert smard.get_week_starts(date(2026, 12, 27), date(2026, 12, 28)) == weeks[1:]
    assert smard.get_week_starts(date(2026, 12, 20), date(2026, 12, 20)) == weeks[:1]
    assert smard.get_week_starts(date(2026, 12, 31), date(2027, 1, 5)) == weeks[2:]


def test_validation_rejects_broken_payloads():
    for payload in ({}, {"unix_seconds": [], "price": []},
                    {"unix_seconds": [1, 2], "price": [1.0]},
                    {"unix_seconds": [1, 1], "price": [1.0, 2.0]},
                    {"unix_seconds": [1, 2], "price": [None, None]},
                    {"unix_seconds": [1, 2], "price": [1.0, "n/a"]}):
        with pytest.raises(InvalidPayload):
            validate_price(payload)
    for payload in ({}, {"series": []}, {"series": [[1, None]]}, {"series": [[1]]},
                    {"series": [[1, 2.0], [1, 3.0]]}):
        with pytest.raises(InvalidPayload):
            validate_smard(payload)
    with pytest.raises(InvalidPayload):
        validate_power({"unix_seconds": [1, 2],
                        "production_types": [{"name": "Solar", "data": [1]}]})


def test_validation_counts_only_real_values():
    assert validate_price({"unix_seconds": [1, 2, 3], "price": [3.0, None, 0.0]}) == 2
    assert validate_smard({"series": [[1, 3.0], [2, None]]}) == 1


def test_to_ranges_groups_consecutive_days():
    d = date.fromisoformat
    days = [d("2026-11-20"), d("2026-11-21"), d("2026-12-19")]
    assert to_ranges(days) == [(d("2026-11-20"), d("2026-11-21")),
                               (d("2026-12-19"), d("2026-12-19"))]


def test_repair_is_limited_to_the_newest_days_and_shares_outage_state(monkeypatch):
    days = [date(2026, 12, d) for d in (1, 5, 6, 10)]
    seen, states = [], []

    def fake_ingest(start, end, w_start, w_end, outages, paused):
        seen.append((start, end))
        states.append(outages)
        return SimpleNamespace(ok=True, status="ok", calls=[], missing_price_days=[])
    monkeypatch.setattr(backfill_gaps, "missing_days", lambda n: days)
    monkeypatch.setattr(backfill_gaps, "ingest", fake_ingest)
    monkeypatch.setattr(backfill_gaps, "load_known_outages", dict)
    monkeypatch.setattr(backfill_gaps, "write_run_log", lambda log: None)
    monkeypatch.setattr("sys.argv", ["backfill_gaps", "--max-days", "3"])
    backfill_gaps.main()
    assert seen == [(days[3], days[3]), (days[1], days[2])]
    assert states[0] is states[1]


def test_report_writes_github_output_and_summary(uploads, monkeypatch, tmp_path):
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    monkeypatch.setattr(run.energy_charts, "get_price", unavailable)
    publish_report([ingest()])
    assert (tmp_path / "output").read_text() == "landed=true\n"
    assert "degraded" in (tmp_path / "summary").read_text()


def job_run(hours_ago, result):
    started = NOW - timedelta(hours=hours_ago)
    state = SimpleNamespace(result_state=SimpleNamespace(value=result) if result else None)
    return SimpleNamespace(start_time=started.timestamp() * 1000, state=state)


@pytest.mark.parametrize(("runs", "problems"), [
    ([], 1),
    ([job_run(3, "SUCCESS")], 0),
    ([job_run(0, None), job_run(20, "SUCCESS")], 0),
    ([job_run(3, "FAILED"), job_run(20, "FAILED"), job_run(60, "SUCCESS")], 1),
    ([job_run(40, "SUCCESS")], 1),
    ([job_run(700, "SUCCESS")], 2),
])
def test_watchdog_needs_recent_runs_and_a_recent_success(runs, problems):
    assert len(watchdog.find_problems(runs, NOW)) == problems


def test_trigger_starts_the_job_once_per_github_attempt(monkeypatch):
    calls = []

    def run_now(**kwargs):
        calls.append(kwargs)
        return SimpleNamespace(response=SimpleNamespace(run_id=7))
    monkeypatch.setattr(trigger_job, "WorkspaceClient",
                        lambda: SimpleNamespace(jobs=SimpleNamespace(run_now=run_now)))
    monkeypatch.setenv("DATABRICKS_JOB_ID", "42")
    monkeypatch.setenv("GITHUB_RUN_ID", "1001")
    monkeypatch.setenv("GITHUB_RUN_ATTEMPT", "2")
    trigger_job.main()
    assert calls == [{"job_id": 42, "idempotency_token": "github-1001-2"}]
