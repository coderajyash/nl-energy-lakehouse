-- Hours with a price but no demand. The last 36 hours are left out: demand arrives later.
SELECT hour_utc
FROM workspace.gold.fact_market_hourly
WHERE load_mw IS NULL
  AND hour_utc < current_timestamp() - INTERVAL 36 HOURS
