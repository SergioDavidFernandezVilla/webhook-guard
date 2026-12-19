BEGIN;
SELECT pg_advisory_xact_lock(62743211);
CREATE TABLE IF NOT EXISTS purchase_orders (
    order_id varchar(80) PRIMARY KEY,
    amount_minor bigint NOT NULL CHECK (amount_minor > 0),
    currency varchar(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS orders_outbox (
    order_id varchar(80) PRIMARY KEY REFERENCES purchase_orders,
    queued_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz
);
CREATE INDEX IF NOT EXISTS orders_pending ON orders_outbox(queued_at, order_id)
    WHERE published_at IS NULL;
CREATE TABLE IF NOT EXISTS orders_inbox (
    order_id varchar(80) PRIMARY KEY REFERENCES purchase_orders,
    received_at timestamptz NOT NULL DEFAULT now()
);
COMMIT;
