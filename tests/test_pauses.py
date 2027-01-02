import json
from datetime import date, datetime, timedelta

import pytest

from ingestion import pauses, run, smard
from ingestion.http_client import SourceUnavailable

FIRST_DAY = date(2027, 1, 4)


def quarters(day):
    first = smard.midnight_ms(day) // 1000
    last = smard.midnight_ms(day + timedelta(days=1)) // 1000
    return list(range(first, last, 900))


class Pipeline:
    def __init__(self, monkeypatch):
        self.files, self.down, self.requests = {}, set(), []
        self.now = None
        self.monkeypatch = monkeypatch
        monkeypatch.setattr(run.time, "sleep", lambda s: None)
        monkeypatch.setattr(run, "market_now", lambda: self.now)
        monkeypatch.setattr(run, "upload_json", self.save)
        monkeypatch.setattr(run, "read_json", lambda path: self.files.get(path))
        monkeypatch.setattr(run, "read_latest_json", self.latest)
        monkeypatch.setattr(run.energy_charts, "get_price", self.price)
        monkeypatch.setattr(run.energy_charts, "get_power", self.power)
        monkeypatch.setattr(run.open_meteo, "get_weather", self.weather)
        monkeypatch.setattr(run.smard, "get_week_starts", self.smard_weeks)
        monkeypatch.setattr(run.smard, "get_week", self.smard_week)

    def save(self, path, payload):
        self.files[path] = json.loads(json.dumps(payload))

    def latest(self, folder):
        paths = sorted(p for p in self.files if p.startswith(f"{folder}/"))
        return self.files[paths[-1]] if paths else None

    def ask(self, source, what):
        self.requests.append((source, what))
        if source in self.down:
            raise SourceUnavailable("HTTP 504")

    def price(self, start, end):
        self.ask(run.PRICE_SOURCE, start)
        return {"unix_seconds": quarters(start), "price": [50.0] * len(quarters(start))}

    def power(self, start, end):
        self.ask(run.POWER_SOURCE, start)
        ts = quarters(start)
        return {"unix_seconds": ts, "production_types": [{"name": "Load", "data": [1.0] * len(ts)}]}

    def weather(self, start, end):
        self.ask(run.WEATHER_SOURCE, start)
        return {"hourly": {"time": ["2027-01-01T00:00"], "temperature_2m": [5.0],
                           "wind_speed_10m": [1.0], "shortwave_radiation": [0.0]}}

    def smard_weeks(self, start, end):
        self.ask(run.BACKUP_PRICE_SOURCE, start)
        self.smard_days = run.days_between(start, end)
        return [1]

    def smard_week(self, week):
        return {"series": [[ts * 1000, 50.0] for d in self.smard_days for ts in quarters(d)]}

    def run_on(self, day_number, hour=14, scheduled=True):
        self.now = datetime.combine(FIRST_DAY + timedelta(days=day_number - 1),
                                    datetime.min.time(), smard.MARKET_TZ).replace(hour=hour)
        self.requests = []
        stamp = self.now.isoformat()
        self.monkeypatch.setattr(run, "now_utc", lambda: stamp)
        self.monkeypatch.setattr("sys.argv", ["run"] + ["--scheduled"] * scheduled)
        try:
            run.main()
        except SystemExit as stop:
            return stop.code
        return 0

    def asked(self, source):
        return [what for name, what in self.requests if name == source]


@pytest.fixture
def pipeline(monkeypatch):
    return Pipeline(monkeypatch)


def test_source_is_paused_after_two_days_and_checked_every_fifth_day(pipeline):
    pipeline.down = {run.POWER_SOURCE}
    results, asked = {}, []
    for day in range(1, 13):
        results[day] = pipeline.run_on(day)
        if pipeline.asked(run.POWER_SOURCE):
            asked.append(day)
        assert pipeline.asked(run.PRICE_SOURCE)
    assert asked == [1, 2, 7, 12]
    assert [day for day, code in results.items() if code] == [2, 7, 12]


def test_recovery_resumes_daily_runs_and_loads_the_missed_days(pipeline):
    pipeline.run_on(0)
    pipeline.down = {run.POWER_SOURCE}
    for day in range(1, 7):
        pipeline.run_on(day)
    pipeline.down = set()
    assert pipeline.run_on(7) == 0
    missed = run.days_between(FIRST_DAY - timedelta(days=1), FIRST_DAY + timedelta(days=6))
    assert set(missed) <= set(pipeline.asked(run.POWER_SOURCE))
    assert pipeline.files[run.PAUSE_FILE] == {}
    assert pipeline.run_on(8) == 0
    assert len(pipeline.asked(run.POWER_SOURCE)) == run.LOOKBACK_DAYS + 2


def test_one_bad_day_does_not_pause(pipeline):
    for day, down in ((1, True), (2, False), (3, True), (4, False)):
        pipeline.down = {run.POWER_SOURCE} if down else set()
        assert pipeline.run_on(day) == 0
        assert pipeline.asked(run.POWER_SOURCE)


def test_several_failures_on_one_day_count_once(pipeline):
    pipeline.down = {run.POWER_SOURCE}
    for hour in (6, 14, 19):
        assert pipeline.run_on(1, hour) == 0
    assert pipeline.files[run.PAUSE_FILE][run.POWER_SOURCE]["failed_days"] == 1


def test_later_runs_on_a_check_day_try_again_without_a_second_alert(pipeline):
    pipeline.down = {run.POWER_SOURCE}
    assert [pipeline.run_on(1), pipeline.run_on(2), pipeline.run_on(2, 19)] == [0, 1, 0]
    assert pipeline.asked(run.POWER_SOURCE)
    pipeline.down = set()
    pipeline.run_on(2, 20)
    assert pipeline.files[run.PAUSE_FILE] == {}


def test_manual_run_checks_a_paused_source_at_once(pipeline):
    pipeline.down = {run.POWER_SOURCE}
    pipeline.run_on(1)
    pipeline.run_on(2)
    pipeline.down = set()
    assert pipeline.run_on(4, scheduled=False) == 0
    assert pipeline.asked(run.POWER_SOURCE)
    assert pipeline.files[run.PAUSE_FILE] == {}


def test_everything_down_stops_all_downloads_and_daily_alerts(pipeline):
    pipeline.down = set(run_sources())
    codes = [pipeline.run_on(day) for day in range(1, 8)]
    assert codes == [1, 1, 0, 0, 0, 0, 1]
    pipeline.run_on(8)
    assert pipeline.requests == []


def run_sources():
    return (run.PRICE_SOURCE, run.POWER_SOURCE, run.BACKUP_PRICE_SOURCE, run.WEATHER_SOURCE)


def test_unreadable_state_runs_normally_and_is_not_overwritten(pipeline, monkeypatch):
    def broken(path):
        raise OSError("volume not reachable")
    monkeypatch.setattr(run, "read_json", broken)
    pipeline.down = {run.POWER_SOURCE}
    pipeline.run_on(1)
    assert pipeline.asked(run.POWER_SOURCE)
    assert run.PAUSE_FILE not in pipeline.files


def test_upload_failure_is_not_blamed_on_the_source(pipeline, monkeypatch):
    monkeypatch.setattr(run, "upload_json", lambda path, payload: denied())
    saved = []
    monkeypatch.setattr(run, "save_known_outages", saved.append)
    pipeline.run_on(1)
    assert saved == [{}]


def denied():
    raise PermissionError("token expired")


def test_state_survives_json():
    known = {"a": pauses.Outage("2027-01-04", "2027-01-05", 2, "2027-01-10")}
    assert pauses.from_json(json.loads(json.dumps(pauses.to_json(known)))) == known
    assert pauses.on_hold(known) == ["a"]
