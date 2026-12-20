# webhook-guard

A Go service that ingests payment gateway webhooks and applies them to a ledger
idempotently and in order. It verifies signatures, stores each event once, validates
state transitions, and defers processing to a worker. It records late events separately
and reconciles against the gateway export. A `naive` route omits the guards so you can
compare both routes under load.

See [architecture and flows](docs/ARCHITECTURE.md) for diagrams and
[the LinkedIn post](docs/LINKEDIN_POST.md) for a shareable summary.

## How it works

- `POST /webhooks/payments` requires an `X-Signature: t=<unix>,v1=<hmac>` header. The HMAC
  covers the raw request body. The default timestamp tolerance is 300 seconds.
- **TX1** (handler) verifies the signature, stores the event once with `ON CONFLICT`,
  and enqueues a River job in the same transaction. It returns 2xx only after commit.
- **TX2** (River worker) locks the charge, validates the transition, updates `charges`,
  appends a ledger entry, and marks `applied_at`. It rejects and records invalid transitions.
- Out-of-order events and events for closed charges go to `late_events`.
- `reconcile` imports the export, compares charge state and amounts, and stores the
  report. The append-only ledger provides an audit trail.

## Getting started

```
cp .env.example .env
docker compose up -d --build
docker compose run --rm migrate
docker compose ps
curl -i localhost:8080/healthz    # 200
curl -i localhost:8080/readyz     # 200 when PostgreSQL responds
```

The one-shot `migrate` service applies `migrations/` as part of `up`. River creates its
own tables (`river_*`) when `serve` starts.

## Dashboard

The dashboard provides a **read-only** view of the event inbox, ledger, charges, late
events, and reconciliation. Caddy serves the static Astro build and proxies `/api/*`
to the Go service on the private Compose network. The browser never receives
`DATABASE_URL` or `WEBHOOK_SIGNING_SECRET`.

```
docker compose --profile dashboard up -d --build dashboard
# Or: make dashboard
curl -i localhost:4321/                # Dashboard HTML
curl -i localhost:4321/api/v1/overview # Read-only JSON API
```

The dashboard runs on `127.0.0.1:${DASHBOARD_PORT}` (default 4321). It supports English
and Spanish in light and dark themes. Pages include Overview, Charges (with ledger,
event, and late-event details), Events, Late Events, Reconciliation, and a guarded vs
naive comparison with baseline data and any published runs.

The visual system, **The Strip Rack**, uses a top bar, paper strips with a punched
`created → authorized → captured` chain, and a bay rail for system status. See
[DESIGN.md](DESIGN.md) and [the design sidecar](.impeccable/design.json) for tokens and
rules, and [PRODUCT.md](PRODUCT.md) for product decisions.

Two opt-in endpoints allow writes:

- `POST /api/v1/demo/webhooks` is available only with `DEMO_MODE=true`. It accepts
  an allowlisted scenario (`accepted`, `duplicate`, `invalid_signature`, `expired`,
  `invalid_transition`), requires same-origin JSON requests, and enforces a rate limit.
  The server computes the signature using its own secret.
- `POST /api/v1/loadgen/runs` is available only with `LOADGEN_INGEST=true`. It validates
  same-origin JSON run reports and stores them in `loadgen_runs` for the live comparison.
  The read-only `GET /api/v1/loadgen/runs` and `GET /api/v1/loadgen/latest` endpoints
  are always available.

For local frontend development with hot reload and an `/api` proxy to `localhost:8080`:

```
cd web
npm ci
npm run dev        # http://localhost:4321
```

## Ingestion

A minimal request body:

```json
{"event_id":"evt_1","type":"payment.captured","charge_id":"ch_1","data":{"amount_minor":1000,"currency":"USD"}}
```

Supported types are `payment.created`, `payment.authorized`, `payment.captured`,
`payment.failed`, and `payment.refunded`. TX1 rejects unknown types with HTTP 400
before persistence. The full request body is stored in `webhook_events.payload`.

`data.amount_minor` is the **movement amount**, such as the amount refunded in
`payment.refunded`. Only `payment.created` sets the original amount in
`charges.amount_minor`. The ledger entry records the movement amount.

## Configuration

Configure the project through environment variables listed in `.env.example`.

- Service: `HTTP_ADDR`, `DATABASE_URL`, `WEBHOOK_SIGNING_SECRET`, `SIGNATURE_TOLERANCE`,
  `WORKER_QUEUE`, `LOG_LEVEL`, `LOG_FORMAT`, `DEMO_MODE`, and `LOADGEN_INGEST`.
- Dashboard: `DASHBOARD_PORT` for Compose and `API_PROXY_TARGET` for the Astro development proxy.
- Loadgen: `LOADGEN_TARGET`, `LOADGEN_WEBHOOK_SECRET`, `LOADGEN_MODE`, `LOADGEN_EVENTS`,
  `LOADGEN_CONCURRENCY`, `LOADGEN_SEED`, `LOADGEN_FORMAT`, `LOADGEN_ROUTE`, and
  `LOADGEN_RESULT_URL`.

`WORKER_QUEUE` selects the River queue. `app` uses `default` and `app-naive` uses `naive`,
so each worker consumes its own jobs. Keep the two implementations on separate queues
to compare them correctly.

## Operations

```
go run ./cmd/webhook-guard replay --from <ts> --to <ts> [--dry-run]
go run ./cmd/webhook-guard reconcile --export <file|->
go run ./cmd/webhook-guard report --last    # Exit code 3 if differences exist
```

`--from` and `--to` accept RFC 3339 timestamps or Unix seconds. The JSON export contains
`batch_id`, `checksum`, and `charges` (`charge_id`, `state`, `amount_minor`, and
`currency`). The checksum is the hex-encoded SHA-256 of the raw bytes of the `charges`
value as it appears in the file.

An export with `charges: []` is valid. `Diff` reports each local charge as `missing_remote`.
The report includes `amount_mismatch`, `state_mismatch`, `currency_mismatch`,
`missing_local`, and `missing_remote`. Artifacts are stored in `reconciliation_exports`
and `reconciliation_reports`. The command also sets `resolved_at` on late events,
keeping them out of the ledger.

The ordering watermark uses `signature_timestamp`, which has one-second resolution.
Events signed in the same second apply in arrival order. An event with a timestamp
earlier than the last applied timestamp is late.

## Guarded vs naive

The default route (`app`, port 8080) is guarded. The comparison route (`app-naive`,
profile `naive`, port 8081) uses a plain `INSERT` and omits locking and transition
validation. Loadgen signs each attempt with a fresh timestamp.

```
# Guarded
docker compose --profile load run --rm \
  -e LOADGEN_MODE=duplicate -e LOADGEN_EVENTS=500 -e LOADGEN_CONCURRENCY=20 \
  -e LOADGEN_SEED=3000 -e LOADGEN_FORMAT=json loadgen

# Naive
docker compose --profile naive up -d --build app-naive
docker compose --profile load run --rm \
  -e LOADGEN_TARGET=http://app-naive:8080 \
  -e LOADGEN_MODE=duplicate -e LOADGEN_EVENTS=500 -e LOADGEN_CONCURRENCY=20 \
  -e LOADGEN_SEED=4000 -e LOADGEN_FORMAT=json loadgen
```

This local Docker Desktop run used Compose PostgreSQL and a concurrency of 20.
Each route received 1,000 requests for 500 logical events. The routes used different
seeds because they shared a database.

| Route | Sent | Accepted | Duplicates | 5xx | p50 ms | p95 ms | p99 ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| guarded (seed 3000) | 1000 | 500 | 500 | 0 | 35.9 | 285.7 | 531.1 |
| naive (seed 4000) | 1000 | 500 | 0 | 500 | 19.6 | 195.5 | 395.6 |

Each route produced 500 events and 500 ledger entries. For duplicate deliveries, the
guarded route returned HTTP 200 with `duplicate`, and the naive route returned HTTP 500.
The latency figures reflect this local run.

Integration scenario 6.5 covers invalid transitions. The guarded route rejects the
transition and records `jobs_rejected_transition`, while the naive route applies it.

### Live comparison in the dashboard

When `LOADGEN_INGEST=true`, loadgen can publish its report after the run. The
`/compare` page shows the latest run per route from `loadgen_runs` (migration `009_`).
With an empty `LOADGEN_RESULT_URL`, loadgen only prints its report.

```
# Enable result ingestion
LOADGEN_INGEST=true docker compose up -d app

# Publish a guarded run
docker compose --profile load run --rm \
  -e LOADGEN_ROUTE=guarded \
  -e LOADGEN_RESULT_URL=http://app:8080/api/v1/loadgen/runs \
  -e LOADGEN_MODE=duplicate -e LOADGEN_EVENTS=500 -e LOADGEN_CONCURRENCY=20 \
  -e LOADGEN_SEED=3000 -e LOADGEN_FORMAT=json loadgen
```

To publish a naive run, set `LOADGEN_TARGET=http://app-naive:8080` and
`LOADGEN_ROUTE=naive`. The baseline table stays visible in `/compare`. Published
runs include their stored `id` and `created_at`.

## Tests

```
go test ./...                              # Unit tests without a database
go build -tags naive ./... && go test -tags naive ./...
go test -tags integration ./internal/...   # Requires Compose and migrations
go test -tags integration ./test/          # Scenarios 6.1–6.4 and guarded 6.5
go test -tags "integration naive" ./test/  # Naive 6.5

cd web && npm ci && npm run check && npm run build   # Dashboard
```

[CI](.github/workflows/ci.yml) runs gofmt, builds and vets both variants, runs their
tests and golangci-lint, and runs integration tests against PostgreSQL 17 with
migrations applied. It also installs dependencies, checks, and builds the dashboard.

## License

[MIT](LICENSE). Copyright (c) 2026 Sergio David Fernández Villa.

## Orders API and benchmark guide

The Java 21 and Spring Boot orders service is an optional companion to the Go
webhook processor. It uses a PostgreSQL outbox, Apache Kafka and an idempotent
consumer. The API accepts orders at `POST /orders` and exposes status with
`GET /orders/{id}`. The project keeps the original Go webhook benchmarks
separate from the Java order benchmarks.

| Guide | Covers |
| --- | --- |
| [Orders operations console](docs/orders-ops.md) | React and TypeScript console, MongoDB read model, local recovery, and CI |
| [Local observability in kind](docs/orders-observability.md) | Ansible and Helm deployment, OpenTelemetry, Prometheus, Grafana, and k6 recovery checks |
| [Order reconciliation console](docs/orders-reconciliation.md) | Angular and RxJS report, Spring Boot filters, and local Playwright results |
| [Orders service](docs/orders.md) | Request format, idempotency, PostgreSQL and Kafka behavior, and local setup |
| [Local Grafana k6 benchmark](docs/orders-k6.md) | Synthetic HTTP load, duplicate requests and recovery verification |
| [AWS EKS experiment](docs/orders-aws.md) | Recorded cloud run, network path, limitations and verified teardown |
| [Terraform lab](deploy/lab/README.md) | Optional AWS infrastructure, prerequisites and teardown |

Use the Docker Compose lab for local measurements. The AWS experiment used a
temporary cluster and its resources were deleted after verification.
