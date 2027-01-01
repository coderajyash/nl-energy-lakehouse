SELECT MAX(ts_utc) AS newest_weather, current_timestamp() AS checked_at
FROM workspace.silver.weather
HAVING COALESCE(MAX(ts_utc), TIMESTAMP '1970-01-01') < current_timestamp() - INTERVAL 12 DAYS
