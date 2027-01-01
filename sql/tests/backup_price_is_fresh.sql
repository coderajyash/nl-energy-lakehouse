SELECT timestamp_seconds(MAX(unix_seconds)) AS newest_backup_price, current_timestamp() AS checked_at
FROM workspace.bronze.price_smard_raw
WHERE price IS NOT NULL
HAVING COALESCE(MAX(unix_seconds), 0) < unix_timestamp(current_timestamp()) - 3 * 86400
