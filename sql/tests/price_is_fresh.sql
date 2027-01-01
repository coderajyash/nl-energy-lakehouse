SELECT MAX(hour_utc) AS newest_price_hour, current_timestamp() AS checked_at
FROM workspace.gold.fact_market_hourly
HAVING COALESCE(MAX(hour_utc), TIMESTAMP '1970-01-01') < current_timestamp() - INTERVAL 12 HOURS
