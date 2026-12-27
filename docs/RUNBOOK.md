# Runbook

What to do when the pipeline reports a problem. Times are UTC.

| Schedule | What runs | Where |
| --- | --- | --- |
| Daily 13:30 | `ingest.yml`: download and land raw files | GitHub Actions |
| Daily 14:45 | `nl-energy-daily-run`: bronze, silver, gold, tests | Databricks |
| Daily 17:00 | `watchdog.yml`: has the Databricks job run in the last 30 h? | GitHub Actions |
| Sunday 10:00 | `repair.yml`: find and re-ingest days with missing prices or demand | GitHub Actions |

## Daily ingestion failed

1. Open the run in GitHub Actions, step **Run python -m ingestion.run**.
2. Each call is listed as `OK`, `FAILED` or `SKIPPED` with the reason.
3. By reason:
   - `SourceUnavailable`: the API is down. Open
     `https://api.energy-charts.info/price?bzn=NL&start=<yesterday>&end=<today>` in a browser.
     If it does not load, wait. The daily look-back and the weekly repair catch up when it is back.
   - `InvalidPayload`: the API answered with something unexpected. Compare with `samples/`.
   - `401` or `403` from Databricks: the token has expired or lost access. Create a new
     token (auto-scoping off) and update the `DATABRICKS_TOKEN` secret.

## Databricks job failed in the tests task

Open the run, task **tests**. The failing check is marked `FAIL` with its bad rows.

- `price_is_fresh`: no new prices for about two days. See "Daily ingestion failed".
- `power_sources_known`: a new source name. Add it to `sql/gold/dim_source.sql`.
- `price_within_bounds`: check the hour against energy-charts.info before widening the bounds.
- Duplicates: should not happen; check `notebooks/02_silver` keys.

`WARN` lines (missing hours or missing demand) do not fail the job. Fix them with a backfill:

```bash
python -m ingestion.run --start <first missing day> --end <last missing day>
```

then **Run now** on the Databricks job.

## Watchdog failed

The Databricks job has not started in 30 hours.

1. Job page, **Schedules & Triggers**: if it says **Paused**, click **Resume**.
2. Check the top of the workspace for a usage-limit message (Free Edition fair-use quota).
   If blocked, wait for the reset.
3. **Run now** once it is unblocked. The next ingestion and repair runs fill any gap.

## Useful queries

```sql
-- Latest data quality results
SELECT * FROM workspace.gold.dq_results ORDER BY run_ts DESC LIMIT 20;

-- Latest ingestion runs and their calls
SELECT started_at, trigger, ok, calls FROM workspace.bronze.ingestion_runs
ORDER BY started_at DESC LIMIT 10;
```
