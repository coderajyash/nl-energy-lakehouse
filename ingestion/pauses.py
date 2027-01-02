from dataclasses import asdict, dataclass
from datetime import date, timedelta

PAUSE_AFTER_DAYS = 2
CHECK_EVERY_DAYS = 5


@dataclass
class Outage:
    first_failed: str
    last_failed: str
    failed_days: int = 1
    next_check: str = ""


def from_json(payload: dict | None) -> dict[str, Outage]:
    return {source: Outage(**fields) for source, fields in (payload or {}).items()}


def to_json(outages: dict[str, Outage]) -> dict:
    return {source: asdict(outage) for source, outage in outages.items()}


def on_hold(outages: dict[str, Outage]) -> list[str]:
    return sorted(source for source, outage in outages.items() if outage.next_check)


def waiting(outages: dict[str, Outage], today: date) -> dict[str, str]:
    return {source: f"down since {outage.first_failed}, next check {outage.next_check}"
            for source, outage in outages.items()
            if str(today) < outage.next_check and outage.last_failed != str(today)}


def days_to_catch_up(outages: dict[str, Outage], today: date) -> dict[str, int]:
    return {source: (today - date.fromisoformat(outage.first_failed)).days + 1
            for source, outage in outages.items()}


def register_failure(outage: Outage | None, today: date) -> Outage:
    if outage is None:
        return Outage(first_failed=str(today), last_failed=str(today))
    if outage.last_failed == str(today):
        return outage
    failed_days = outage.failed_days + 1
    next_check = ""
    if failed_days >= PAUSE_AFTER_DAYS:
        next_check = str(today + timedelta(days=CHECK_EVERY_DAYS))
    return Outage(outage.first_failed, str(today), failed_days, next_check)


def update(outages: dict[str, Outage], delivered: set, refused: set,
           today: date) -> tuple[dict[str, Outage], list[str]]:
    updated = {source: outage for source, outage in outages.items() if source not in delivered}
    newly_paused = []
    for source in sorted(refused - delivered):
        before = outages.get(source)
        after = register_failure(before, today)
        updated[source] = after
        if after.next_check and after != before:
            newly_paused.append(source)
    return updated, newly_paused
