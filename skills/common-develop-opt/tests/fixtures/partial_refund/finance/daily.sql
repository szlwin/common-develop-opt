SELECT (succeeded_at AT TIME ZONE 'Asia/Shanghai')::date AS business_day,
       -SUM(cents) AS refund_delta_cents
FROM refund_ledger
GROUP BY business_day;
