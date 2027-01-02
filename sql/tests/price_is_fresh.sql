WITH newest AS (
  SELECT MAX(hour_utc) AS newest_price_hour FROM workspace.gold.fact_market_hourly
),
paused AS (
  SELECT coalesce(max_by(coalesce(paused_sources, array()), started_at), array()) AS sources
  FROM workspace.bronze.ingestion_runs
  WHERE to_timestamp(started_at) > current_timestamp() - INTERVAL 2 DAYS
)
SELECT n.newest_price_hour, current_timestamp() AS checked_at
FROM newest n CROSS JOIN paused p
WHERE COALESCE(n.newest_price_hour, TIMESTAMP '1970-01-01') < current_timestamp() - INTERVAL 12 HOURS
  AND NOT (array_contains(p.sources, 'energy-charts-price') AND array_contains(p.sources, 'smard'))
