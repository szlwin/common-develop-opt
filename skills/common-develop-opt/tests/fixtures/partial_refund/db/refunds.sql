ALTER TABLE orders ADD COLUMN refunded_cents BIGINT NOT NULL DEFAULT 0;
CREATE TABLE refund_ledger (
    refund_id VARCHAR(64) PRIMARY KEY,
    order_id VARCHAR(64) NOT NULL REFERENCES orders(order_id),
    cents BIGINT NOT NULL CHECK (cents > 0),
    succeeded_at TIMESTAMP WITH TIME ZONE NOT NULL
);
