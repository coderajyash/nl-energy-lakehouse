# Runbook

## Schedule

| Time | What runs | Where |
| --- | --- | --- |
| Daily 05:37 UTC | `ingest.yml`, only if the last run was incomplete | GitHub Actions |
| Daily 13:37 UTC | `ingest.yml`, then the Databricks job | GitHub Actions |
| Daily 17:23 UTC | `watchdog.yml` | GitHub Actions |
| Daily 18:37 UTC | `ingest.yml` again, if the last run was incomplete | GitHub Actions |
| Daily 23:00 Amsterdam | `nl-energy-daily-run`, as a safety net | Databricks |
| Sunday 10:07 UTC | `repair.yml`, then the Databricks job | GitHub Actions |

GitHub sometimes starts scheduled runs hours late, or drops them. The Databricks job waits for
the download, so the order stays correct. Prices for tomorrow are only requested after 13:00
Amsterdam time, when they are published.

GitHub switches off schedules in a public repo after 60 days without activity. The nightly
Databricks run then fails on `price_is_fresh`, so keep its failure email switched on.

## Reading an ingestion run

The summary page of each GitHub run lists every file.

| Run status | Meaning |
| --- | --- |
| `ok` | Nothing failed |
| `degraded` | Every day has prices, but another download failed |
| `failed` | At least one day has no price from either source |
| `paused` | Both price sources are paused, so there are no new prices |

| File status | Meaning |
| --- | --- |
| `ok` | Saved in Databricks |
| `pending` | Not published yet, such as tomorrow's prices before 13:00 |
| `failed` | Tried and failed, with the reason |
| `skipped` | The endpoint failed twice in a row, or the 30 minutes for the run were used up |
| `paused` | The source is on a break after a long outage, see below |

## Paused source

A source that delivers nothing for two days in a row is paused. It is then tried every fifth
day, while the other sources keep loading daily.

| Moment | What happens |
| --- | --- |
| First failed day | The run stays green if prices are complete |
| Second failed day | The source is paused and the run fails once, which sends an email |
| Days in between | The source is not called and its freshness test stays quiet |
| Every fifth day | The source is tried. If it is still down, one reminder email |
| First success | Daily loading resumes and the missed days are loaded |

To try a paused source sooner, start **Daily ingestion** by hand. Manual runs ignore the pause.
The state is in `_state/outages.json` in the landing volume. The two limits are
`PAUSE_AFTER_DAYS` and `CHECK_EVERY_DAYS` in `ingestion/pauses.py`.

## Ingestion failed

| Message | What to do |
| --- | --- |
| `gave up after 5 tries` | The source is down. Later runs catch up. After a long outage, start **Weekly gap repair** by hand |
| `time budget` | A source was very slow. The next run picks up the rest |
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
| `no_rejected_files` | See below |
| `*_no_duplicates` | Check the merge keys in `notebooks/02_silver.ipynb` |
| `fact_market_no_null_price` | Check the hour in `silver.price` |

`ERROR` means the test itself could not run. The message is printed above it.

Tests that start with `warn__` do not fail the job. `warn__price_from_backup` is normal
during an Energy-Charts outage. For `warn__price_sources_disagree`, compare the listed hours
on both sites. To fill missing hours, demand or weather, start **Weekly gap repair** by hand, or reload the days and then run the job:

```bash
python -m ingestion.run --start 2026-12-01 --end 2026-12-03
```

## Damaged file

Bronze leaves the whole file out and lists it in `bronze.rejected_files`. Everything else is
loaded, and silver keeps the values it already had.

1. Open the file in the volume and check what is wrong. Save a copy if the cause is unclear.
2. Load the same days again. A file with the same name is replaced:

   ```bash
   python -m ingestion.run --start 2026-12-01 --end 2026-12-01
   ```

3. If the file had another name, for example one file for a whole month, delete it after
   the days are loaded.
4. Run the Databricks job again. The test passes when no damaged files are left.

## Watchdog failed

**No run succeeded in the last 48 h:** open the latest failed run and use the table above.

**No run started in the last 30 h:**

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
