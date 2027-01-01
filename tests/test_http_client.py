import pytest

from ingestion import http_client


class FakeResponse:
    def __init__(self, status, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body, headers or {}

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise http_client.requests.HTTPError(f"HTTP {self.status_code}", response=self)


@pytest.fixture
def waits(monkeypatch):
    recorded = []
    monkeypatch.setattr(http_client.time, "sleep", recorded.append)
    return recorded


def serve(monkeypatch, *responses):
    queue = iter(responses)
    monkeypatch.setattr(http_client.requests, "get", lambda *a, **k: next(queue))


def test_server_errors_are_retried_then_succeed(monkeypatch, waits):
    serve(monkeypatch, FakeResponse(503), FakeResponse(504), FakeResponse(200, {"ok": 1}))
    assert http_client.fetch("https://example.test", {}) == {"ok": 1}
    assert len(waits) == 2


def test_invalid_json_is_retried(monkeypatch, waits):
    serve(monkeypatch, FakeResponse(200, ValueError("cut off")), FakeResponse(200, {"ok": 1}))
    assert http_client.fetch("https://example.test", {}) == {"ok": 1}


def test_rate_limit_wait_is_respected_and_capped(monkeypatch, waits):
    serve(monkeypatch,
          FakeResponse(429, headers={"Retry-After": "7"}),
          FakeResponse(429, headers={"Retry-After": "3600"}),
          FakeResponse(200, {"ok": 1}))
    assert http_client.fetch("https://example.test", {}) == {"ok": 1}
    assert waits == [7.0, http_client.MAX_RATE_LIMIT_WAIT]


def test_hanging_source_raises_source_unavailable(monkeypatch, waits):
    def hang(*a, **k):
        raise http_client.requests.Timeout("read timed out")
    monkeypatch.setattr(http_client.requests, "get", hang)
    with pytest.raises(http_client.SourceUnavailable):
        http_client.fetch("https://example.test", {}, tries=3)
    assert len(waits) == 2


def test_client_error_is_not_retried(monkeypatch, waits):
    serve(monkeypatch, FakeResponse(404))
    with pytest.raises(http_client.requests.HTTPError):
        http_client.fetch("https://example.test", {})
    assert waits == []


def test_backoff_grows_and_is_capped():
    assert 7.5 <= http_client.backoff_seconds(1) <= 15
    assert 150 <= http_client.backoff_seconds(10) <= 300
