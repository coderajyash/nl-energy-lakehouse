WITH paused AS (
  SELECT coalesce(max_by(coalesce(paused_sources, array()), started_at), array()) AS sources
  FROM workspace.bronze.ingestion_runs
  WHERE to_timestamp(started_at) > current_timestamp() - INTERVAL 2 DAYS
)
SELECT explode(sources) AS paused_source FROM paused
