# Order reconciliation console

This read-only Angular, TypeScript and RxJS console compares order delivery
and ledger status using Spring Boot and PostgreSQL.

- Delivery is queued, published, or received. A recorded consumer receipt
  takes precedence over the publication timestamp.
- A ledger entry matches on order ID, currency and amount in minor units.
  Zero, one and multiple matches show as missing, matched and multiple.
- Filter by exact order ID, delivery and ledger state. The report uses an
  ascending order ID cursor, with at most 50 orders per page.
- RxJS cancels the previous request as soon as a filter changes. Outdated
  successful or failed responses cannot replace the latest search.

## Run locally

```sh
docker compose -p wgrecon -f docker-compose.yml -f compose.orders.yml -f compose.reconciliation.yml up -d --build --wait reconciliation
```

Open http://localhost:18090. The console uses a same-origin read-only proxy
through Caddy. See the [orders guide](orders.md) for sample traffic.

## Run the browser tests

Use a dedicated local lab. Tests seed synthetic records in PostgreSQL, and
delaying the relay keeps queued test fixtures stable.

```sh
export RECONCILIATION_RELAY_INITIAL_DELAY=PT5M
docker compose -p wgrecon -f docker-compose.yml -f compose.orders.yml -f compose.reconciliation.yml up -d --build --wait reconciliation
npm ci --prefix reconciliation-console
python -m pip install playwright==1.66.0
python -m playwright install chromium
python bench/orders/reconciliation.py
docker compose -p wgrecon -f docker-compose.yml -f compose.orders.yml -f compose.reconciliation.yml down
```

The [recorded local run](orders-reconciliation-results.json) verified combined
filters, pagination, keyboard navigation, retry and rejection of write
requests and invalid filters. Axe reported zero violations on the tested
390-by-844 viewport. Playwright held a successful API response and injected a
delayed HTTP error to exercise stale-response handling. These are behavioral
tests and do not measure latency.
