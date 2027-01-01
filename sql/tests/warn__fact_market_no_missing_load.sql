SELECT hour_utc
FROM workspace.gold.fact_market_hourly
WHERE load_mw IS NULL
  AND hour_utc < current_timestamp() - INTERVAL 36 HOURS
