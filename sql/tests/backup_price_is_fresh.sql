WITH newest AS (
  SELECT timestamp_seconds(MAX(unix_seconds)) AS newest_backup_price
  FROM workspace.bronze.price_smard_raw
  WHERE price IS NOT NULL
),
paused AS (
  SELECT coalesce(max_by(coalesce(paused_sources, array()), started_at), array()) AS sources
  FROM workspace.bronze.ingestion_runs
  WHERE to_timestamp(started_at) > current_timestamp() - INTERVAL 2 DAYS
)
SELECT n.newest_backup_price, current_timestamp() AS checked_at
FROM newest n CROSS JOIN paused p
WHERE COALESCE(n.newest_backup_price, TIMESTAMP '1970-01-01') < current_timestamp() - INTERVAL 3 DAYS
  AND NOT array_contains(p.sources, 'smard')
