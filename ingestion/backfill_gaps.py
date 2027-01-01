import argparse
import os
import sys
import time
from datetime import date, timedelta

from databricks.sdk import WorkspaceClient

from ingestion.report import publish_report
from ingestion.run import ingest, write_run_log

GAP_SQL = """
WITH days AS (
  SELECT explode(sequence(date_sub(current_date(), {days}), date_sub(current_date(), 1),
                          INTERVAL 1 DAY)) AS d
),
have AS (
  SELECT to_date(ts_ams) AS d, COUNT(DISTINCT date_trunc('HOUR', ts_utc)) AS hours
  FROM workspace.silver.price
  WHERE ts_ams >= date_sub(current_date(), {days} + 1)
  GROUP BY 1
),
have_load AS (
  SELECT to_date(ts_ams) AS d, COUNT(DISTINCT date_trunc('HOUR', ts_utc)) AS hours
  FROM workspace.silver.power
  WHERE source = 'Load' AND ts_ams >= date_sub(current_date(), {days} + 1)
  GROUP BY 1
)
SELECT CAST(days.d AS STRING)
FROM days LEFT JOIN have USING (d) LEFT JOIN have_load USING (d)
WHERE least(coalesce(have.hours, 0), coalesce(have_load.hours, 0)) < 23
ORDER BY 1
"""


def missing_days(days: int) -> list[date]:
    w = WorkspaceClient()
    resp = w.statement_execution.execute_statement(
        statement=GAP_SQL.format(days=days),
        warehouse_id=os.environ["DATABRICKS_WAREHOUSE_ID"],
        wait_timeout="50s",
    )
    while resp.status.state.value in ("PENDING", "RUNNING"):
        time.sleep(5)
        resp = w.statement_execution.get_statement(resp.statement_id)
    if resp.status.state.value != "SUCCEEDED":
        raise RuntimeError(f"gap query failed: {resp.status.error}")
    rows = (resp.result.data_array if resp.result else None) or []
    return [date.fromisoformat(r[0]) for r in rows]


def to_ranges(days: list[date]) -> list[tuple[date, date]]:
    ranges: list[tuple[date, date]] = []
    for d in sorted(days):
        if ranges and d == ranges[-1][1] + timedelta(days=1):
            ranges[-1] = (ranges[-1][0], d)
        else:
            ranges.append((d, d))
    return ranges


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=90)
    parser.add_argument("--max-days", type=int, default=30)
    args = parser.parse_args()

    days = missing_days(args.days)
    if not days:
        print("no gaps found")
        return
    print(f"{len(days)} incomplete days, repairing the newest {min(len(days), args.max_days)}")
    down: set = set()
    logs = []
    for s, e in reversed(to_ranges(days[-args.max_days:])):
        print(f"backfilling {s} to {e}")
        log = ingest(s, e, None, None, down)
        write_run_log(log)
        logs.append(log)
    publish_report(logs)
    if not all(log.ok for log in logs):
        sys.exit(1)


if __name__ == "__main__":
    main()
