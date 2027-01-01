# Runbook

## Schedule

| Time | What runs | Where |
| --- | --- | --- |
| Daily 13:37 UTC | `ingest.yml`, then the Databricks job | GitHub Actions |
| Daily 17:00 UTC | `watchdog.yml` | GitHub Actions |
| Daily 18:37 UTC | `ingest.yml` again, if the last run was incomplete | GitHub Actions |
| Daily 23:00 Amsterdam | `nl-energy-daily-run`, as a safety net | Databricks |
| Sunday 10:07 UTC | `repair.yml`, then the Databricks job | GitHub Actions |

GitHub sometimes starts scheduled runs late. The Databricks job waits for the download, so
the order stays correct.

## Reading an ingestion run

The summary page of each GitHub run lists every file.

| Run status | Meaning |
| --- | --- |
| `ok` | Nothing failed |
| `degraded` | Every day has prices, but another download failed |
| `failed` | At least one day has no price from either source |

| File status | Meaning |
| --- | --- |
| `ok` | Saved in Databricks |
| `pending` | Not published yet, such as tomorrow's prices before 13:00 |
| `failed` | Tried and failed, with the reason |
| `skipped` | The source had already failed in this run |

## Ingestion failed

| Message | What to do |
| --- | --- |
| `gave up after 5 tries` | The source is down. Later runs catch up. After a long outage, start **Weekly gap repair** by hand |
| `InvalidPayload` | The response changed. Open the URL and compare it with `ingestion/validate.py` |
| `401`, `403` or `PermissionDenied` | Create a new Databricks token and update the `DATABRICKS_TOKEN` secret |
| **Start the Databricks job** failed | Check `DATABRICKS_JOB_ID` and that the token may run jobs |

## Databricks tests failed

Open the **tests** task. Failing tests are marked `FAIL` and show the rows that caused it.

| Test | What to do |
| --- | --- |
| `price_is_fresh` | Neither source has new prices. Check the latest ingestion run |
| `backup_price_is_fresh` | SMARD stopped delivering. Check the site and `ingestion/smard.py` |
| `demand_is_fresh` | Once Energy-Charts is back, start **Weekly gap repair** by hand |
| `weather_is_fresh` | Check Open-Meteo |
| `power_sources_known` | Add the new source to `sql/gold/dim_source.sql` |
| `price_within_bounds` | Check the hour on energy-charts.info before changing the limits |
| `*_no_duplicates` | Check the merge keys in `notebooks/02_silver.ipynb` |
| `fact_market_no_null_price` | Check the hour in `silver.price` |

`ERROR` means the test itself could not run. The message is printed above it.

Tests that start with `warn__` do not fail the job. `warn__price_from_backup` is normal
during an Energy-Charts outage. For `warn__price_sources_disagree`, compare the listed hours
on both sites. To fill missing hours or demand, reload the days and then run the job:

```bash
python -m ingestion.run --start 2026-12-01 --end 2026-12-03
```

## Watchdog failed

The Databricks job has not started for 30 hours.

1. Open the job and check **Schedules & Triggers**. Resume the schedule if it is paused.
2. Look for a usage limit message in the workspace. If there is one, wait for the reset.
3. Click **Run now**.

## Useful queries

Latest test results:

```sql
SELECT * FROM workspace.gold.dq_results ORDER BY run_ts DESC LIMIT 20;
```

Latest ingestion runs:

```sql
SELECT started_at, trigger, status, missing_price_days, calls
FROM workspace.bronze.ingestion_runs
ORDER BY started_at DESC
LIMIT 10;
```

Price source per day:

```sql
SELECT to_date(hour_utc) AS day, price_source, COUNT(*) AS hours
FROM workspace.gold.fact_market_hourly
GROUP BY 1, 2
ORDER BY day DESC
LIMIT 30;
```
