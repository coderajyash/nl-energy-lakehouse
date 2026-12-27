"""Find days with missing prices or demand in silver and re-ingest them.

Runs weekly in GitHub Actions (repair.yml). Short outages are covered by the daily
look-back; this catches longer ones once the source is back. Needs DATABRICKS_HOST,
DATABRICKS_TOKEN and DATABRICKS_WAREHOUSE_ID.
"""
import argparse
import os
import sys
import time
from datetime import date, timedelta

from databricks.sdk import WorkspaceClient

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
WHERE least(coalesce(have.hours, 0), coalesce(have_load.hours, 0)) < 23   -- 23: spring clock change
ORDER BY 1
"""


def missing_days(days: int) -> list[date]:
    w = WorkspaceClient()
    resp = w.statement_execution.execute_statement(
        statement=GAP_SQL.format(days=days),
        warehouse_id=os.environ["DATABRICKS_WAREHOUSE_ID"],
        wait_timeout="50s",
    )
    while resp.status.state.value in ("PENDING", "RUNNING"):   # cold warehouse start
        time.sleep(5)
        resp = w.statement_execution.get_statement(resp.statement_id)
    if resp.status.state.value != "SUCCEEDED":
        raise RuntimeError(f"gap query failed: {resp.status.error}")
    rows = (resp.result.data_array if resp.result else None) or []
    return [date.fromisoformat(r[0]) for r in rows]


def to_ranges(days: list[date]) -> list[tuple[date, date]]:
    """Group dates into consecutive ranges: [1,2,3,7] -> [(1,3), (7,7)]."""
    ranges: list[tuple[date, date]] = []
    for d in sorted(days):
        if ranges and d == ranges[-1][1] + timedelta(days=1):
            ranges[-1] = (ranges[-1][0], d)
        else:
            ranges.append((d, d))
    return ranges


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=90, help="how far back to look")
    args = parser.parse_args()

    gaps = to_ranges(missing_days(args.days))
    if not gaps:
        print("no gaps found")
        return
    ok = True
    for s, e in gaps:
        print(f"backfilling {s} to {e}")
        log = ingest(s, e, None, None)   # prices and generation; weather has its own lag
        write_run_log(log)
        ok &= log.ok
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
