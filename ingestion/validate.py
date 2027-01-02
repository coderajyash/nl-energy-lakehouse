class InvalidPayload(ValueError):
    pass


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise InvalidPayload(message)


def _require_unique(timestamps: list, name: str) -> None:
    _require(len(set(timestamps)) == len(timestamps), f"{name}: duplicate timestamps")


def _require_numbers(values: list, name: str) -> None:
    _require(all(v is None or isinstance(v, int | float) for v in values),
             f"{name}: a value is not a number")


def validate_price(payload: dict) -> int:
    ts, price = payload.get("unix_seconds"), payload.get("price")
    _require(isinstance(ts, list) and isinstance(price, list), "price: missing arrays")
    _require(len(ts) > 0, "price: no rows")
    _require(len(ts) == len(price), "price: unix_seconds and price lengths differ")
    _require_unique(ts, "price")
    _require_numbers(price, "price")
    filled = sum(p is not None for p in price)
    _require(filled > 0, "price: every value is empty")
    return filled


def validate_smard(payload: dict) -> int:
    series = payload.get("series")
    _require(isinstance(series, list) and len(series) > 0, "smard: no rows")
    _require(all(isinstance(p, list) and len(p) == 2 for p in series), "smard: malformed rows")
    _require_unique([p[0] for p in series], "smard")
    _require_numbers([p[1] for p in series], "smard")
    filled = sum(p[1] is not None for p in series)
    _require(filled > 0, "smard: every value is empty")
    return filled


def validate_power(payload: dict) -> int:
    ts, types = payload.get("unix_seconds"), payload.get("production_types")
    _require(isinstance(ts, list) and len(ts) > 0, "power: no timestamps")
    _require(isinstance(types, list) and len(types) > 0, "power: no production types")
    _require_unique(ts, "power")
    for t in types:
        _require(len(t.get("data") or []) == len(ts), f"power: length mismatch for {t.get('name')}")
        _require_numbers(t["data"], f"power: {t.get('name')}")
    filled = sum(v is not None for t in types for v in t["data"])
    _require(filled > 0, "power: every value is empty")
    return filled


def validate_weather(payload: dict) -> int:
    hourly = payload.get("hourly") or {}
    time_col = hourly.get("time")
    _require(isinstance(time_col, list) and len(time_col) > 0, "weather: no hours")
    _require_unique(time_col, "weather")
    for col in ("temperature_2m", "wind_speed_10m", "shortwave_radiation"):
        _require(len(hourly.get(col) or []) == len(time_col), f"weather: length mismatch in {col}")
        _require_numbers(hourly[col], f"weather: {col}")
    return len(time_col)
