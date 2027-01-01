SELECT MAX(ts_utc) AS newest_demand, current_timestamp() AS checked_at
FROM workspace.silver.power
WHERE source = 'Load'
HAVING COALESCE(MAX(ts_utc), TIMESTAMP '1970-01-01') < current_timestamp() - INTERVAL 7 DAYS
