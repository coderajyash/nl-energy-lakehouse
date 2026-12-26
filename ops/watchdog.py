"""Fail loudly if the Databricks job has stopped being triggered.

A failed run sends an email. A run that never starts (paused schedule, blocked
workspace) sends nothing, which is how the job went silent from 22 Nov to
23 Dec 2026. This check runs on GitHub's side, outside Databricks, so it still works
when Databricks does not. A failed workflow run makes GitHub email the owner.
Needs DATABRICKS_HOST, DATABRICKS_TOKEN and DATABRICKS_JOB_ID.
"""
import os
import sys
from datetime import UTC, datetime
from itertools import islice

from databricks.sdk import WorkspaceClient

MAX_HOURS_WITHOUT_RUN = 30   # the job runs daily; 30 h allows for small delays


def hours_since(epoch_ms: int, now: datetime) -> float:
    started = datetime.fromtimestamp(epoch_ms / 1000, tz=UTC)
    return (now - started).total_seconds() / 3600


def main() -> None:
    job_id = int(os.environ["DATABRICKS_JOB_ID"])
    w = WorkspaceClient()
    runs = list(islice(w.jobs.list_runs(job_id=job_id, limit=5), 5))
    now = datetime.now(UTC)
    if not runs:
        print("UNHEALTHY: the job has no runs at all")
        sys.exit(1)

    latest = max(runs, key=lambda r: r.start_time or 0)
    age = hours_since(latest.start_time, now)
    state = latest.state.result_state.value if latest.state and latest.state.result_state else "RUNNING"
    print(f"latest run started {age:.1f} h ago, result: {state}, {latest.run_page_url}")

    if age > MAX_HOURS_WITHOUT_RUN:
        print(f"UNHEALTHY: no run started in the last {MAX_HOURS_WITHOUT_RUN} h. "
              "Check whether the schedule is paused or the workspace is blocked.")
        sys.exit(1)
    print("healthy: the scheduler is triggering the job")


if __name__ == "__main__":
    main()
