SELECT p.ts_utc, p.price_eur_mwh, s.price AS smard_price_eur_mwh
FROM workspace.silver.price p
JOIN workspace.bronze.price_smard_raw s ON s.unix_seconds = unix_timestamp(p.ts_utc)
WHERE p.price_source = 'energy-charts'
  AND ABS(p.price_eur_mwh - s.price) > 0.05
