import time
from collections import Counter

FAILURES_TO_OPEN = 2


class Outages:
    def __init__(self, budget_seconds: float):
        self.deadline = time.monotonic() + budget_seconds
        self.failures = Counter()
        self.delivered: set[str] = set()
        self.refused: set[str] = set()

    def reason_to_skip(self, source: str) -> str | None:
        if self.is_down(source):
            return "source marked down earlier in this run"
        if time.monotonic() > self.deadline:
            return "time budget for this run is used up"
        return None

    def is_down(self, source: str) -> bool:
        return self.failures[source] >= FAILURES_TO_OPEN

    def failed(self, source: str) -> None:
        self.failures[source] += 1
        self.refused.add(source)

    def answered(self, source: str) -> None:
        self.failures[source] = 0
