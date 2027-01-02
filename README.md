# NL Energy Lakehouse

[![CI](https://github.com/coderajyash/nl-energy-lakehouse/actions/workflows/ci.yml/badge.svg)](https://github.com/coderajyash/nl-energy-lakehouse/actions/workflows/ci.yml)

I built this project to answer one question: **what makes electricity cheap or expensive in
the Netherlands?**

Every day it downloads Dutch electricity prices, the power produced by each source, and the
weather. Databricks cleans and checks the data, and a Power BI report reads the result. The
data starts on 1 January 2025.

## What I found

All numbers are from my data up to 13 November 2026.

![Market overview page](powerbi/screenshots/Market_overview.png)

### 1. Power is cheapest at lunchtime and most expensive in the evening

On average the cheapest hour of the day is **13:00 at 47.7 EUR/MWh** and the most
expensive is **19:00 at 153.6 EUR/MWh**, about three times more. There is also a smaller
morning peak around 07:00.

### 2. On spring afternoons the price goes below zero

In April and May the average price at 13:00 and 14:00 is negative. This means producers
were paying to get rid of electricity, because there was so much solar power at midday.

| Hour | April | May |
| --- | --- | --- |
| 12:00 | 8.7 | 2.7 |
| 13:00 | **-6.7** | **-8.5** |
| 14:00 | **-6.2** | **-5.3** |
| 15:00 | 10.9 | 11.9 |

*(EUR/MWh, Amsterdam time, April and May of 2025 and 2026 together)*

Over the whole period there were **989 hours** with a negative price, mostly in spring
and early summer.

### 3. Greener days are cheaper days

![Price drivers page](powerbi/screenshots/Price_drivers.png)

I split the 682 days into four groups by how much of the power came from renewable
sources:

| Days | Renewable share | Average price (EUR/MWh) |
| --- | --- | --- |
| Least green quarter | 1–10% | 124.3 |
| Second quarter | 10–18% | 111.4 |
| Third quarter | 18–30% | 95.7 |
| Greenest quarter | 30–72% | 78.7 |

On the greenest days power cost about **37% less** than on the least green days.

## How it works

```mermaid
flowchart LR
    EC[Energy-Charts] --> GH
    SM[SMARD] --> GH
    OM[Open-Meteo] --> GH
    GH[GitHub Actions<br/>download and validate] --> LV
    subgraph Databricks
        LV[(Landing volume)] --> B[Bronze] --> S[Silver] --> G[Gold] --> T[Tests]
    end
    G --> BI[Power BI]
```

1. GitHub Actions runs the download at 13:37 UTC. Each response is validated and saved in
   Databricks exactly as it came. If something was missing, it tries again at 18:37 and
   05:37 UTC.
2. When the download finishes, GitHub starts the Databricks job:
   - **Bronze** turns the raw files into rows.
   - **Silver** fixes types and time zones, removes duplicates and picks the price source.
   - **Gold** builds the tables for the report.
   - **Tests** checks the result and fails the job if something is wrong.
3. Power BI reads the gold tables.

![Databricks job runs](docs/pipeline_run.png)

The download runs on GitHub because Databricks Free Edition limits outbound internet access.

### Data sources

| Source | Data | Resolution |
| --- | --- | --- |
| [Energy-Charts](https://api.energy-charts.info) | Prices, generation per source, demand | 15 minutes |
| [SMARD](https://www.smard.de) | Prices, as a backup and a cross-check | 15 minutes |
| [Open-Meteo](https://open-meteo.com) | Temperature, wind and sunlight at De Bilt | 1 hour |

All three are free and need no API key.

### Gold tables

![Power BI data model](powerbi/screenshots/model_view.png)

| Table | One row is |
| --- | --- |
| `fact_market_hourly` | one hour, with price, price source, demand and weather |
| `fact_generation_hourly` | one hour for one power source |
| `dim_date` | one day |
| `dim_time` | one hour of the day |
| `dim_source` | one power source, and whether it is renewable |

On 13 November 2026 this was about 16,000 hours of prices and 147,000 rows of generation,
built from 915,000 rows of 15-minute data.

## When something goes wrong

| Problem | What happens |
| --- | --- |
| A source is slow or returns errors | Five attempts with growing pauses, one day per request |
| One day or one endpoint keeps failing | The other days and endpoints still load |
| A source is down for two days in a row | It is paused and tried every fifth day; the rest keeps running daily |
| A source hangs for a long time | New downloads stop after 30 minutes and the next run continues |
| Energy-Charts is down | Prices come from SMARD; demand and generation are filled in later |
| Both price sources are down | The run fails and lists the days without prices, but Databricks still processes what arrived |
| A response is empty or malformed | It is rejected before it reaches Databricks |
| A landed file is damaged | Bronze sets it aside and loads the rest, then the tests fail and name the file |
| A day was missed | Each run reloads the last few days, and a weekly job repairs gaps in prices, demand and weather |
| The Databricks job stops starting or keeps failing | A daily watchdog on GitHub fails |

Failed runs send me an email. Every download is logged in `bronze.ingestion_runs` and every
test result in `gold.dq_results`. The [runbook](docs/RUNBOOK.md) explains what to do in each
case.

### Data tests

These fail the job:

- duplicate hours in either fact table
- an hour without a price, or a price outside -500 to 4,000 EUR/MWh
- a power source that is not in `dim_source`
- a landed file that could not be read
- old data: prices over 12 hours, backup prices over 3 days, demand over 7 days or weather
  over 12 days

These only warn:

- missing hours, or hours without demand or weather
- prices from the last 7 days that came from the backup
- prices that differ by more than 0.05 EUR/MWh between the two sources

## Problems I ran into

### The clock change

On 26 October 2025 the clocks went back, so 02:00 to 02:45 happened twice. With local time
as the key, four prices would have been overwritten. I use UTC as the key and keep local
time in its own column.

### Values that were not power plants

The test for unknown sources failed on its first run. The data also contained "Renewable
share of load", "Renewable share of generation" and "Cross border electricity trading". I
marked them as non-generation so they stay out of the totals.

### A job that stopped without telling me

From 22 November to 23 December 2026 the Databricks job did not start at all. A job that
never starts sends no failure email, so I added the watchdog, which runs outside Databricks.

### Depending on one source

Energy-Charts went down twice in late December 2026. After the first outage I added retries
and gap repair. During the second it stayed down longer than any retry could cover, so I
added SMARD. Both sources now load every day, which keeps the backup tested and lets me
compare the two.

### One failed day that blocked the rest

On 2 January 2027 a delayed run asked for the next day's prices before they were published,
got an error and skipped every other day. I now request tomorrow only after publication, track
prices and generation separately, and give up on an endpoint after two failures in a row.

## Known limitations

- Solar looks too low in the source data: 23 GWh in October 2026, against 2,533 GWh of gas
  and 2,109 GWh of wind. I have not found the cause, so I use the renewable share only to
  compare days with each other.
- Demand and generation have no backup source.
- Weather comes from one station and arrives about five days late.
- New gold tables are visible before the data tests have run.
- The Power BI report is a desktop file and has to be refreshed by hand.

## Running it yourself

You need Python 3.12 and a Databricks workspace. Free Edition is enough.

1. Clone this repo into Databricks as a Git folder and run the two files in `sql/setup`.
2. Create a job that runs the four notebooks in order. Set the job parameter `repo_root` to
   the path of the Git folder.
3. Add these GitHub Actions secrets: `DATABRICKS_HOST`, `DATABRICKS_TOKEN`,
   `DATABRICKS_WAREHOUSE_ID` and `DATABRICKS_JOB_ID`.
4. Start the **Daily ingestion** workflow.

To load history, set `DATABRICKS_HOST` and `DATABRICKS_TOKEN` locally and choose the dates:

```bash
pip install -r requirements.txt
python -m ingestion.run --start 2026-12-01 --end 2026-12-31
```

To check the code:

```bash
pip install -r requirements-dev.txt
ruff check .
pytest
```

## Project structure

```text
.github/workflows/   ingestion, gap repair, watchdog and CI
ingestion/           download, validation and upload
ops/                 job trigger and watchdog
notebooks/           bronze, silver, gold and tests
sql/                 setup, gold tables and data tests
tests/               unit tests
powerbi/             report and screenshots
docs/                runbook and images
```

## Next steps

- Move the gold tables to dbt
- Find out why solar is so low
- Add more weather stations, including one at sea
- Forecast tomorrow's price

## Credits

Electricity data: [Energy-Charts](https://energy-charts.info) (Fraunhofer ISE) and
Bundesnetzagentur | [SMARD.de](https://www.smard.de) (CC BY 4.0).
Weather data: [Open-Meteo](https://open-meteo.com).
