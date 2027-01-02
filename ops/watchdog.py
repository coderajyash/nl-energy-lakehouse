import os
import sys
from datetime import UTC, datetime
from itertools import islice

from databricks.sdk import WorkspaceClient

MAX_HOURS_WITHOUT_RUN = 30
MAX_HOURS_WITHOUT_SUCCESS = 48


def hours_since(epoch_ms: int, now: datetime) -> float:
    started = datetime.fromtimestamp(epoch_ms / 1000, tz=UTC)
    return (now - started).total_seconds() / 3600


def result_of(run) -> str:
    return run.state.result_state.value if run.state and run.state.result_state else "RUNNING"


def find_problems(runs: list, now: datetime) -> list[str]:
    if not runs:
        return ["the job has no runs at all"]
    problems = []
    if min(hours_since(r.start_time, now) for r in runs) > MAX_HOURS_WITHOUT_RUN:
        problems.append(f"no run started in the last {MAX_HOURS_WITHOUT_RUN} h, check whether "
                        "the schedule is paused or the workspace is blocked")
    successes = [hours_since(r.start_time, now) for r in runs if result_of(r) == "SUCCESS"]
    if not successes or min(successes) > MAX_HOURS_WITHOUT_SUCCESS:
        problems.append(f"no run succeeded in the last {MAX_HOURS_WITHOUT_SUCCESS} h, "
                        "open the latest failed run")
    return problems


def main() -> None:
    job_id = int(os.environ["DATABRICKS_JOB_ID"])
    runs = list(islice(WorkspaceClient().jobs.list_runs(job_id=job_id, limit=25), 25))
    now = datetime.now(UTC)
    for run in runs[:5]:
        print(f"{hours_since(run.start_time, now):5.1f} h ago  {result_of(run)}  {run.run_page_url}")

    problems = find_problems(runs, now)
    for problem in problems:
        print(f"::error title=Pipeline unhealthy::{problem}")
    if problems:
        sys.exit(1)
    print("healthy: the job starts and succeeds")


if __name__ == "__main__":
    main()
