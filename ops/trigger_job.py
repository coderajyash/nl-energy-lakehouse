import os

from databricks.sdk import WorkspaceClient


def main() -> None:
    run = os.environ.get("GITHUB_RUN_ID", "")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "1")
    started = WorkspaceClient().jobs.run_now(
        job_id=int(os.environ["DATABRICKS_JOB_ID"]),
        idempotency_token=f"github-{run}-{attempt}" if run else None,
    )
    print(f"started Databricks run {started.response.run_id}")


if __name__ == "__main__":
    main()
