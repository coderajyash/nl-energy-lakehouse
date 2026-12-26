-- Fails when the newest price is older than 12 hours ago.
-- Normally gold holds prices up to tomorrow evening (day-ahead), so this only fires
-- after about two days without new data: a source outage or stopped ingestion.
SELECT MAX(hour_utc) AS newest_price_hour, current_timestamp() AS checked_at
FROM workspace.gold.fact_market_hourly
HAVING MAX(hour_utc) < current_timestamp() - INTERVAL 12 HOURS
