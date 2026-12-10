# AGENTS.md — webhook-guard

Read this guide in full before changing code. Repository instructions take precedence
over skill guidance. Report any conflict that affects the work.

## Repository overview

This Go service ingests payment gateway webhooks and applies them to a ledger
**idempotently and in order**. It verifies signatures, stores each event once, and
applies only allowed charge state transitions. A worker handles processing, late
events are recorded separately, and a reconciliation job compares against the gateway
export. The `naive` build lets loadgen demonstrate how the system behaves without
the guards.

Tasks 1–9 are complete, the bugs in `tasks/10-plan-bugs.md` are fixed, and the
dashboard in `tasks/11-plan-dashboard.md` was implemented and redesigned with
Impeccable as "The Strip Rack" on 2026-11-24. The live guarded vs naive comparison uses
migration `009_loadgen_runs` and an endpoint gated by `LOADGEN_INGEST`. CI
(`.github/workflows/ci.yml`) and golangci-lint (`.golangci.yml`) are configured.
Base claims about behavior on the code or an actual run.

## Stack

- Go 1.24 (`go.mod`), module `github.com/sergiodavidfv/webhook-guard`. Local toolchain: 1.26.3.
- chi, pgx, and River are listed in `go.mod` with verified checksums in `go.sum`.
- PostgreSQL 17 (`postgres:17-alpine`) with migrations run by `migrate/migrate:v4.18.3`.
- Multi-stage Docker build (`golang:1.24-alpine` → `alpine:3.21`). Binaries are installed at
  `/usr/local/bin/webhook-guard` and `/usr/local/bin/loadgen`. The image runs as the
  unprivileged `app` user with `EXPOSE 8080` and `ENTRYPOINT ["webhook-guard"]`.
- Compose services: `postgres`, `migrate` (one-shot), `app`, `app-naive` (profile `naive`),
  `loadgen` (profile `load`), and `dashboard` (profile `dashboard`).
- Dashboard: Astro 7 (`output: static`), Svelte 5 islands, and Tailwind 4 in `web/`.
  Caddy 2 serves the build and proxies `/api/*` to `app:8080`. Node 22 runs at build time only.

## Commands

Use the direct equivalent if GNU Make is unavailable.

| Make target | Direct equivalent |
| --- | --- |
| `make up` | `docker compose up -d --build` |
| `make down` | `docker compose down` |
| `make logs` | `docker compose logs -f app` (`SERVICE=<svc>` for another service) |
| `make ps` | `docker compose ps` |
| `make build` | `docker compose build` |
| `make migrate` | `docker compose run --rm migrate` |
| `make naive` | `docker compose --profile naive up -d --build app-naive` |
| `make load` | `docker compose --profile load run --rm loadgen` |
| `make dashboard` | `docker compose --profile dashboard up -d --build dashboard` |
| `make dashboard-dev` | `cd web && npm run dev` |
| `make test` | `go test ./...` |
| `make tidy` | `go mod tidy` |

Local verification without starting containers:

```
go build ./...
go build -tags naive ./...
go vet ./...
go test ./...
gofmt -l .                     # Expect no output
docker compose config --quiet  # Validate Compose configuration and interpolation
```

If golangci-lint is on `PATH`, run `golangci-lint run` and
`golangci-lint run --build-tags "integration naive"`. CI uses `.golangci.yml`.
The `migrate` CLI requires a running PostgreSQL instance (`docker compose up -d postgres`).

## Repository layout

```
cmd/webhook-guard/     main binary: serve | replay | reconcile | report
cmd/loadgen/           load generator for both routes, signs each attempt
internal/config/       environment and flag loading
internal/api/          dashboard JSON API (/api/v1), with opt-in demo and loadgen writes
internal/handler/      HTTP: raw body -> signature verification -> TX1 (store and enqueue) -> 200
internal/middleware/   slog logging with correlation_id
internal/signature/    t=...,v1=... header parsing and constant-time comparison
internal/guard/        mutually exclusive guarded and naive implementations
internal/store/        pool and transaction helpers, one file per table
internal/worker/       job consumer: TX2, state transitions, and ledger
internal/reconcile/    gateway export reconciliation
test/                  integration tests
migrations/            001–009 in golang-migrate format
web/                   Astro dashboard and Svelte islands, with dist as build output
.github/workflows/     CI: build/vet/test in both variants, lint, PostgreSQL integration, and web
.golangci.yml          golangci-lint configuration (standard set, integration build tag)
tasks/                 numbered work plans (10 and 11 are current)
docs/                  architecture diagrams and material for sharing
PRODUCT.md             product requirements for future interfaces
DESIGN.md              The Strip Rack visual system, tokens, and rules
.impeccable/           review snapshots, surface briefs, design.json, and design decisions
```

Add a new table in `store/` in its own `<table>.go` file. Put queries that span
multiple tables in the file that owns the transaction.

## Guarded and naive routes

`internal/guard/` contains two mutually exclusive implementations selected by build tag:

- `guarded.go` (`//go:build !naive`, default) uses `ON CONFLICT`, advisory locking, and transition validation.
- `naive.go` (`//go:build naive`) uses a plain `INSERT` and omits locking and transition validation.

1. Keep the guarded safeguards intact when fixing a failing test or scenario.
2. Apply behavior changes to both implementations of the same interface and build with and
   without `-tags naive`.
3. Use the naive route only for comparison. Keep it out of production and out of the
   guarded implementation.

## Domain invariants

- **Idempotency.** A repeated delivery produces one effect. Enforce uniqueness through
  `webhook_events` and `ON CONFLICT`. Avoid a pre-insert `SELECT`.
- **Ordering.** Out-of-order events cannot regress a charge state. Allowed transitions live
  in `internal/worker/transitions.go`. Reject and record unlisted transitions.
- **Two transactions.** TX1 (HTTP request) stores the event and enqueues the job. TX2
  (worker) applies the effect. Keep heavy work and network calls out of TX1.
- **HTTP 200 after commit.** Return 2xx only after the event is persisted. If TX1 fails,
  return an error so the gateway retries.
- **Late events.** Events that arrive after closure go to `late_events`. Reconciliation
  sets `resolved_at` on them and leaves the ledger untouched.
- **Signature.** Parse `t=<ts>,v1=<hmac>` and compare in constant time. Reject timestamps
  outside the tolerance (300 seconds by default).
- **Reconciliation.** Compare the local charge state and amounts with the gateway export
  (`reconciliation_exports`). Report differences as artifacts and leave ledger entries intact.
- **Append-only ledger.** Add new entries for corrections. Never update or delete existing
  `ledger_entries` rows.
- **Read-only dashboard.** Read PostgreSQL only through `store/`. The frontend uses
  the API and receives neither the database URL nor the signing secret. The only writes
  are `POST /api/v1/demo/webhooks` (requires `DEMO_MODE=true`, an allowlisted scenario,
  same origin, and a rate limit) and `POST /api/v1/loadgen/runs` (requires
  `LOADGEN_INGEST=true`, same origin, validated JSON, and one row per run).
  Adding a dashboard write requires an explicit decision.
- **Visual system.** `DESIGN.md` defines the tokens and rules, with
  `.impeccable/design.json` as its sidecar. Preserve the punched revision chain
  (`RevisionStrip`) and status stamp as the signature components.

## Migrations

- Use consecutive, zero-padded `NNN_description.sql` names. The next number is `010`.
  Use one file per table and one change per migration number.
- Add a new migration for changes to an already applied migration.
- Get the maintainer's confirmation for every `ALTER` or `DROP` that affects existing
  data and document it in the same turn.
- Run `docker compose run --rm migrate` (service `migrate`, `-path=/migrations`).
  Use that service for migrations against the Compose database.

## Configuration

Configuration comes from environment variables. See `.env.example` and Compose's
`x-app-env`. Document variable names only.

- Service: `HTTP_ADDR`, `DATABASE_URL`, `WEBHOOK_SIGNING_SECRET`, `SIGNATURE_TOLERANCE`,
  `WORKER_QUEUE`, `LOG_LEVEL`, `LOG_FORMAT`, `DEMO_MODE`, and `LOADGEN_INGEST`.
- Dashboard: `DASHBOARD_PORT` and, for frontend development only, `API_PROXY_TARGET`.
- Loadgen: `LOADGEN_TARGET`, `LOADGEN_WEBHOOK_SECRET`, `LOADGEN_MODE`, `LOADGEN_EVENTS`,
  `LOADGEN_CONCURRENCY`, `LOADGEN_SEED`, `LOADGEN_FORMAT`, `LOADGEN_ROUTE`, and `LOADGEN_RESULT_URL`.

Never read, print, or quote `.env` or expose environment values in logs, tests, or reports.
Add a new secret to `.env.example` using a placeholder. Add a default to `x-app-env`
only if it is safe for development. Keep real credentials out of Compose, Dockerfiles,
tests, and fixtures.

## Code conventions

- Write code, identifiers, code comments, commit messages, and documentation in English.
  Use Spanish in conversations with the maintainer.
- Pass `context.Context` first to functions that use the database or network. Propagate
  the context and create `context.Background` only in `main`.
- Wrap errors with `%w` and operation context (`fmt.Errorf("insert webhook event: %w", err)`).
  Avoid `_ = err`, panics in handlers, and recovery that swallows errors.
- Log through `log/slog` with structured fields such as `event_id`, `charge_id`, and
  `correlation_id`. Keep `fmt.Print` out of logging. The default is `LOG_FORMAT=json`.
- Use parameterized SQL (`$1`, `$2`). Keep input out of string concatenation in queries,
  paths, and commands.
- Return explicit HTTP error codes and small JSON bodies. Keep raw internal errors private.
- Use table-driven tests in the same package in `_test.go` files. Name the scenario in
  English (`TestWebhook_DuplicateDeliveryIsIdempotent`). Test signature and idempotency logic
  without a database. Tag tests that require PostgreSQL with `integration` and use Compose's database.

## Workflow

1. Read the entire package you will touch before editing. Its files are short.
2. Make a targeted change. Ask before renaming packages or moving files for organization.
3. Run applicable checks and report their actual results under **Status / Changes /
   Verification / Action for the maintainer / Notes**. Say whether verification included
   running the service against PostgreSQL.

## Completion criteria

- `go build ./...`, `go build -tags naive ./...`, and `go vet ./...` pass, and `gofmt -l .` is empty.
- `go test ./...` and `go test -tags naive ./...` pass. A new test covers the motivating
  case for a code change, including regression coverage for bug fixes.
- If golangci-lint is on `PATH`, both `golangci-lint run` and
  `golangci-lint run --build-tags "integration naive"` pass.
- For changes to Compose, Dockerfiles, or migrations, run `docker compose config --quiet`,
  and when applicable run `docker compose up -d` and `docker compose run --rm migrate`.
- For changes to `web/` or `internal/api/`, run `cd web && npm ci && npm run check && npm run build`,
  `docker compose --profile dashboard up -d --build dashboard`, and smoke-test the pages.
- Resolve obsolete TODOs and justify any TODO you add.

## Prohibited actions

- Reading, writing, or committing `.env`, keys, tokens, SQL data dumps, or any credentials.
  `*.md` and `.env*` are intentionally in `.dockerignore`.
- Running `DROP`, `TRUNCATE`, `DELETE` or `UPDATE` without `WHERE`, or removing volumes
  (`docker compose down -v`) without explicit maintainer confirmation and an identified
  database. Use local environments by default.
- Force-pushing, destructive rebases, or rewriting history.
- Editing `.idea/` by hand. The IDE manages it.
- Leaving dead code for later, stubs that silently return `nil`, or handlers that return
  200 before persisting the event.

## Existing decisions

- Every item in `tasks/10-plan-bugs.md` is resolved. The plan records the decisions.
- CI and lint are configured in `.github/workflows/ci.yml` and `.golangci.yml`.
  The live guarded vs naive comparison uses migration `009_loadgen_runs` and the
  `LOADGEN_INGEST` opt-in endpoint.
