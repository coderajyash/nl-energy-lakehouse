from datetime import date

import pytest

from ingestion import http_client, run
from ingestion.backfill_gaps import to_ranges
from ingestion.validate import InvalidPayload, validate_power, validate_price


class FakeResponse:
    def __init__(self, status, body=None):
        self.status_code, self._body, self.headers = status, body, {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(http_client.time, "sleep", lambda s: None)
    monkeypatch.setattr(run.time, "sleep", lambda s: None)


def test_server_errors_are_retried_then_succeed(monkeypatch):
    responses = iter([FakeResponse(503), FakeResponse(502), FakeResponse(200, {"ok": 1})])
    monkeypatch.setattr(http_client.requests, "get", lambda *a, **k: next(responses))
    assert http_client.fetch("https://example.test", {}) == {"ok": 1}


def test_outage_raises_source_unavailable(monkeypatch):
    def timeout(*a, **k):
        raise http_client.requests.Timeout("read timed out")
    monkeypatch.setattr(http_client.requests, "get", timeout)
    with pytest.raises(http_client.SourceUnavailable):
        http_client.fetch("https://example.test", {}, tries=3)


def test_client_error_is_not_retried(monkeypatch):
    calls = []
    monkeypatch.setattr(http_client.requests, "get",
                        lambda *a, **k: calls.append(1) or FakeResponse(404))
    with pytest.raises(RuntimeError):
        http_client.fetch("https://example.test", {})
    assert len(calls) == 1


def test_backoff_grows_and_is_capped():
    assert 7.5 <= http_client.backoff_seconds(1) <= 15
    assert 150 <= http_client.backoff_seconds(10) <= 300


def test_validation_rejects_empty_and_mismatched_payloads():
    assert validate_price({"unix_seconds": [1, 2], "price": [3.0, 4.0]}) == 2
    with pytest.raises(InvalidPayload):
        validate_price({"unix_seconds": [], "price": []})
    with pytest.raises(InvalidPayload):
        validate_power({"unix_seconds": [1, 2], "production_types": [{"name": "Solar", "data": [1]}]})


def test_validation_counts_only_real_values():
    assert validate_price({"unix_seconds": [1, 2, 3], "price": [3.0, None, 0.0]}) == 2
    assert validate_power({"unix_seconds": [1, 2],
                           "production_types": [{"name": "Load", "data": [5.0, None]}]}) == 1
    with pytest.raises(InvalidPayload):
        validate_price({"unix_seconds": [1, 2], "price": [None, None]})


def test_one_source_down_does_not_stop_the_others(monkeypatch):
    uploaded = []
    monkeypatch.setattr(run, "upload_json", lambda path, payload: uploaded.append(path))

    def down(*a):
        raise http_client.SourceUnavailable("energy-charts down")
    monkeypatch.setattr(run.energy_charts, "get_price", down)
    monkeypatch.setattr(run.energy_charts, "get_power", lambda *a: pytest.fail("should be skipped"))
    hourly = {"time": ["2026-12-20T00:00"], "temperature_2m": [5.0],
              "wind_speed_10m": [10.0], "shortwave_radiation": [0.0]}
    monkeypatch.setattr(run.open_meteo, "get_weather", lambda *a: {"hourly": hourly})

    log = run.ingest(date(2026, 12, 20), date(2026, 12, 21), date(2026, 12, 15), date(2026, 12, 20))

    assert not log.ok
    assert [c["status"] for c in log.calls] == ["failed", "skipped", "ok"]
    assert uploaded == ["weather/2026-12-15_2026-12-20.json"]


def test_to_ranges_groups_consecutive_days():
    d = date.fromisoformat
    days = [d("2026-11-20"), d("2026-11-21"), d("2026-12-19")]
    assert to_ranges(days) == [(d("2026-11-20"), d("2026-11-21")), (d("2026-12-19"), d("2026-12-19"))]
