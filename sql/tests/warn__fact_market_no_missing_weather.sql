SELECT hour_utc
FROM workspace.gold.fact_market_hourly
WHERE temperature_c IS NULL
  AND hour_utc < current_timestamp() - INTERVAL 7 DAYS
