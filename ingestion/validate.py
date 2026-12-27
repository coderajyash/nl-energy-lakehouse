"""Check an API response has the expected shape before it is landed.

A response that is empty or malformed is rejected instead of being written to the
volume, so bronze never has to cope with a broken file. Each check returns how many
real values it found, so the run log shows it when a source sends mostly empty values.
"""


class InvalidPayload(ValueError):
    """The response does not have the shape the pipeline expects."""


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise InvalidPayload(message)


def validate_price(payload: dict) -> int:
    ts, price = payload.get("unix_seconds"), payload.get("price")
    _require(isinstance(ts, list) and isinstance(price, list), "price: missing arrays")
    _require(len(ts) > 0, "price: no rows")
    _require(len(ts) == len(price), "price: unix_seconds and price lengths differ")
    filled = sum(p is not None for p in price)
    _require(filled > 0, "price: every value is empty")
    return filled


def validate_power(payload: dict) -> int:
    ts, types = payload.get("unix_seconds"), payload.get("production_types")
    _require(isinstance(ts, list) and len(ts) > 0, "power: no timestamps")
    _require(isinstance(types, list) and len(types) > 0, "power: no production types")
    for t in types:
        _require(len(t.get("data") or []) == len(ts), f"power: length mismatch for {t.get('name')}")
    filled = sum(v is not None for t in types for v in t["data"])
    _require(filled > 0, "power: every value is empty")
    return filled


def validate_weather(payload: dict) -> int:
    hourly = payload.get("hourly") or {}
    time_col = hourly.get("time")
    _require(isinstance(time_col, list) and len(time_col) > 0, "weather: no hours")
    for col in ("temperature_2m", "wind_speed_10m", "shortwave_radiation"):
        _require(len(hourly.get(col) or []) == len(time_col), f"weather: length mismatch in {col}")
    return len(time_col)
