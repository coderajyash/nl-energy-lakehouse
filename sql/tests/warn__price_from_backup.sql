SELECT hour_utc, price_eur_mwh, price_source
FROM workspace.gold.fact_market_hourly
WHERE price_source <> 'energy-charts'
  AND hour_utc >= current_timestamp() - INTERVAL 7 DAYS
