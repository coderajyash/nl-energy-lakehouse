WITH newest AS (
  SELECT MAX(ts_utc) AS newest_weather FROM workspace.silver.weather
),
paused AS (
  SELECT coalesce(max_by(coalesce(paused_sources, array()), started_at), array()) AS sources
  FROM workspace.bronze.ingestion_runs
  WHERE to_timestamp(started_at) > current_timestamp() - INTERVAL 2 DAYS
)
SELECT n.newest_weather, current_timestamp() AS checked_at
FROM newest n CROSS JOIN paused p
WHERE COALESCE(n.newest_weather, TIMESTAMP '1970-01-01') < current_timestamp() - INTERVAL 12 DAYS
  AND NOT array_contains(p.sources, 'open-meteo')
