import os


def _append(env_name: str, text: str) -> None:
    path = os.environ.get(env_name)
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def _one_line(text: str) -> str:
    return " ".join(str(text).split())


def publish_report(logs: list) -> None:
    lines = ["| Status | File | Values | Reason |", "| --- | --- | --- | --- |"]
    for log in logs:
        for call in log.calls:
            error = _one_line(call["error"])
            lines.append(f"| {call['status']} | {call['path']} | {call['rows']} "
                         f"| {error.replace('|', '/')} |")
            if call["status"] == "failed":
                print(f"::warning title={call['source']} failed::{call['path']}: {error}")
        if log.missing_price_days and not log.ok:
            print("::error title=Prices missing from every source::"
                  + ", ".join(log.missing_price_days))
    landed = any(c["status"] == "ok" for log in logs for c in log.calls)
    statuses = ", ".join(log.status for log in logs)
    _append("GITHUB_STEP_SUMMARY", "\n".join([f"### Ingestion: {statuses}", "", *lines]))
    _append("GITHUB_OUTPUT", f"landed={str(landed).lower()}")
