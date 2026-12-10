# 11 — Dashboard plan (Astro + Caddy)

> Phases 1–8 are complete. Impeccable redesigned the dashboard on 2026-11-24.
> Verification included build, vet, and tests for both build tags, integration tests
> against Compose PostgreSQL, `npm run check`, `npm run build`, `docker compose config`,
> and browser smoke tests of all seven pages at 1920, 900, 768, and 390 pixels in both
> languages and themes. Both scope decisions were confirmed. Migration
> `009_loadgen_runs` and the opt-in `LOADGEN_INGEST` endpoint later added the live
> guarded vs naive comparison (see D-2).
>
> **The Strip Rack redesign (2026-11-24).** The Impeccable pass replaced the Revision
> Block direction and updated `DESIGN.md`, `.impeccable/design.json`, and the surface
> brief. The decision board is under `.impeccable/`. The redesign added a control bay
> with manila paper strips, a punched revision chain and status stamp, and top
> navigation tabs that wrap on mobile. Tables become slips on smaller screens,
> including inside the drawer. The responsive chart uses a time axis and can expand
> its window from 60 to 1440 minutes. Links are readable on manila, Back closes the
> drawer, live announcements omit polling updates, and the skip link becomes inert
> with the shell. The pass also removed unused tokens and classes.
>
> The dashboard has read-only access to PostgreSQL through the Go JSON API.
> Service configuration and secrets stay server-side.

## Objective

Give users a visual way to inspect events, charges, the ledger, late events, metrics,
and reconciliation while preserving the service's invariants. The English and
Spanish UI demonstrates the guards, with browser captures used to evaluate design
iterations.

## Architecture

```
Browser ──► Caddy :4321 ──┬── /            → Astro static (web/dist)
                          └── /api/v1/*    → app:8080 (Go JSON API)
                                                    │
                                                 store/ ──► PostgreSQL
```

- Caddy serves the static Astro build and proxies `/api/*` to `app:8080` on the
  same origin. CORS headers are unnecessary.
- In development, `npm run dev` uses the Vite proxy for `/api` to `http://localhost:8080`.
- The frontend uses the API and has no PostgreSQL connection or access to
  `WEBHOOK_SIGNING_SECRET`.

## Scope decisions

### D-1 — Demo panel (limited writes, disabled by default)

**Decision: The maintainer approved a demo panel with strict controls.**

The panel lets users observe acceptance, duplicate delivery, and invalid transitions
from the browser. The endpoint is constrained as follows:

- `DEMO_MODE=false` by default. When disabled, the route returns 404 and
  `/api/v1/capabilities` tells the UI to hide the panel.
- `POST /api/v1/demo/webhooks` accepts one allowlisted scenario (`accepted`,
  `duplicate`, `invalid_signature`, `expired`, or `invalid_transition`). The
  server chooses the event ID, charge ID, amount, currency, and event type. IDs
  use `evt_demo_` or `ch_demo_` followed by a random suffix.
- Requires `Content-Type: application/json`. If supplied, `Sec-Fetch-Site` must
  be `same-origin` and `Origin` must match the host. The endpoint sends no CORS headers.
- A global in-memory rate limit allows 20 requests per minute.
- The Go process computes the HMAC with its own secret and calls the real handler
  in process, exercising the same signature check and TX1.
- Compose binds the dashboard port to loopback (`127.0.0.1`) by default.
- The UI labels results as demo results. The ID prefixes identify demo events.

### D-2 — Live guarded vs naive comparison

**Decision: Show live runs alongside the static baseline.**

The CLI already measures both routes. The dashboard displays those real results
through an opt-in ingestion endpoint. Users run loadgen from the CLI.

Migration `009_loadgen_runs` adds storage for run reports. Loadgen publishes its
report when it finishes using `LOADGEN_RESULT_URL` and `LOADGEN_ROUTE`. When
`LOADGEN_INGEST=true`, the service validates same-origin JSON and persists one
row per run. The `/compare` page calls `GET /api/v1/loadgen/latest` to show the
latest run per route and keeps the README baseline visible.

## Go JSON API (`internal/api/`)

`newRouter` mounts the routes under `/api/v1`. Error responses contain
`{"error":{"code","message"}}`. All responses use `Cache-Control: no-store`.
The API validates limits and uses parameterized SQL.

| Endpoint | Data |
| --- | --- |
| `GET /capabilities` | UI flags (`demo_enabled`) |
| `GET /overview` | Total, pending, and applied events, charges by state, ledger, late events, metrics for the last hour, latest report, and database ping |
| `GET /metrics?minutes=60` | One-minute buckets from `metrics` |
| `GET /events?limit=&before_id=&status=&type=&charge_id=` | `webhook_events` with keyset pagination by `id` |
| `GET /events/{event_id}` | Event and related ledger or late-event entry |
| `GET /charges?state=&q=&limit=&offset=` | Charges and a total for pagination |
| `GET /charges/{charge_id}` | Charge, ledger, events, and late events |
| `GET /late-events?resolved=` | Late events and `resolved_at` |
| `GET /reconciliation/latest` | Latest report, counts, and differences |
| `GET /reconciliation/reports?limit=` | Report history |
| `GET /loadgen/runs?limit=` | Loadgen run history |
| `GET /loadgen/latest` | Latest run per route (guarded and naive) |
| `POST /demo/webhooks` | Allowlisted scenario when `DEMO_MODE=true` |
| `POST /loadgen/runs` | Ingest a loadgen report when `LOADGEN_INGEST=true` |

The new reads in `store/` live with their tables as required by AGENTS.md:
`metrics.List`, `webhook_events.List/Get/CountEvents`, `charges.List/Get/CountByState`,
`ledger.Count/GetBySourceEvent`, `late_events.List/Count`, and `reports.List`.

## Frontend (`web/`)

- Astro `output: 'static'`, Svelte 5 islands, Tailwind v4 with CSS tokens, and
  originally planned self-hosted `@fontsource-variable/inter` for offline use.
  A custom SVG chart keeps the dependency list small.
- Pages: `/` (overview), `/charges` (table or cards with a detail drawer),
  `/events`, `/late`, `/reconciliation`, `/compare`, and `/demo` (visible when
  `demo_enabled`).
- The site is static. Detail views read their query strings after hydration.
- Polling runs every five seconds and pauses on `visibilitychange`. The UI has a
  refresh button, uses `AbortController`, and shows loading skeletons and retryable errors.
- Typed English and Spanish dictionaries live in `src/i18n/{en,es}.ts`. The header
  language switch persists in `localStorage`, with `navigator.language` as the
  default. The UI synchronizes `<html lang>` and formats dates and numbers with `Intl`.
- The top bar carries the brand, tools, and tabs on desktop and mobile. Below 900 px,
  tables switch to cards and secondary columns can be hidden when space is limited.
  The overview log also switches to cards on mobile.

## Design direction — The Strip Rack

- Each webhook appears as a paper strip in an approach control bay. Strips keep their
  identity as their state is stamped and are filed in arrival order. Late events go
  into a side bay. Reconciliation appears as a clearance sheet.
- The palette uses rack `#0F1415`, bay `#171D1F`, manila paper `#E9DFC8`, and ink
  `#1D211D`. Green, amber, red, blue, and violet are reserved for status. Archivo
  is for UI, Archivo Narrow for bay labels, and Azeret Mono for IDs, timestamps, and
  amounts. Use 1 px rules, 2–4 px radii, a 4/8 spacing scale, and tabular numerals.
- The punched `created → authorized → captured` chain uses filled cells for
  completed steps, a mark for the current step, dashed cells for future steps, and
  a strike for rejection. The clearance stamp sits on the reconciliation sheet.
- The top bar holds the brand, six tabs, language and theme controls, and the Local
  indicator. Four metric strips precede the event board and bay rail. The activity
  chart follows. On mobile, tables and drawer contents become slips.
- Dark is the default design reference. Light uses the same rack layout. Status stamps
  use text, and the UI supports visible focus, a skip link, and `prefers-reduced-motion`.
- Use `DESIGN.md` and the portable tokens in `.impeccable/design.json` to evaluate
  new screens.

## Packaging

- `web/Dockerfile` builds with `node:22-alpine` (`npm ci && npm run build`) and
  runs with `caddy:2-alpine`, `web/dist`, and `web/Caddyfile`.
- `web/Caddyfile` routes `/api/*`, `/healthz`, and `/readyz` to `app:8080`.
  The other routes use `file_server` with a fallback. Caddy enables gzip/zstd,
  caching for `/_astro/*`, and security headers including CSP.
- The `dashboard` service in `docker-compose.yml` uses the `dashboard` profile,
  binds `127.0.0.1:${DASHBOARD_PORT:-4321}:80`, depends on `app`, and has a health check.
- Packaging includes `web/.dockerignore`, sample variable names in `.env.example`
  (`DASHBOARD_PORT`, `DEMO_MODE`, and `API_PROXY_TARGET`), ignore rules for
  `web/node_modules/`, `web/dist/`, and `web/.astro/`, and a tracked `package-lock.json`.
- Make targets: `dashboard`, `dashboard-dev`, and `dashboard-build`.
- The README documents how to run the dashboard. AGENTS.md records the layout
  and the read-only rule.

## Phases

1. API, store reads, unit tests for helpers, and endpoint integration tests.
2. Astro scaffolding, tokens, layout, localization, API client, and development proxy.
3. Overview and metrics.
4. Charge list, filters, and detail drawer.
5. Events and late events.
6. Reconciliation and the static `/compare` page.
7. Live updates, usability, accessibility, responsive layout, and the gated Demo panel.
8. Caddy, Docker, Compose, Makefile, documentation, and full verification.

## Implementation status

- **Go:** `internal/api` exposes `/api/v1/{capabilities,overview,metrics,events,charges,late-events,reconciliation/*,loadgen/*}`.
  `DEMO_MODE` gates `POST /demo/webhooks` and `LOADGEN_INGEST` gates `POST /loadgen/runs`.
  Store reads are grouped by table, including `loadgen_runs` (migration `009_`).
  Unit tests cover parameters, demo, and ingestion. Integration tests cover the endpoints.
- **Web:** Seven Astro pages use Svelte islands, The Strip Rack tokens, and custom
  components. The responsive SVG chart has a time axis and an accessible data table.
  The site pauses polling when hidden, uses typed English and Spanish translations,
  and supports light and dark themes. Drawers trap focus and make the shell inert.
  Pages handle empty, loading, and error states. Tables become slips on tablet
  and mobile, including inside drawers.
- **Redesign:** `PRODUCT.md`, `DESIGN.md`, and `.impeccable/design.json` are tracked.
  Surface briefs live in `.impeccable/surfaces/`. Working decision material in
  `.impeccable/mocks/decision/` stays outside the production build.
- **Packaging:** `web/Caddyfile`, `web/Dockerfile` (Node to Caddy), the Compose
  dashboard service (loopback port 4321 and health check), Make targets,
  `.env.example`, `.gitignore`, and `.dockerignore`.
- **Recorded verification for The Strip Rack:** Go build, vet, and tests passed for both
  builds. Integration tests passed for both tags against Compose PostgreSQL. The web
  install, Astro and Svelte checks, build, Compose validation, and dashboard startup
  passed. All seven pages were smoke-tested at 1920, 1440, 1024, 900, 768, 390, and
  320 px in both languages and themes. The browser console was clean and
  `impeccable detect --json --changed` returned zero findings. The Demo page was
  tested with `DEMO_MODE=true` and then disabled again. The panel displayed one
  primary action and visible result IDs. Existing tests still cover the demo endpoint.
  Full reconciliation finished with 3,690 matches and zero differences.
- **Outside scope:** Automated visual regression. Visual iteration uses manual captures.
  The live comparison is complete.

## Verification

```
go build ./...; go build -tags naive ./...
go vet ./...; go vet -tags "integration naive" ./...
gofmt -l .; go test ./...; go test -tags naive ./...
go test -p 1 -tags integration ./internal/... ./test/
go test -p 1 -tags "integration naive" ./internal/... ./test/

cd web; npm ci; npm run check; npm run build

docker compose config --quiet
docker compose --profile dashboard up -d --build
curl.exe -i http://localhost:4321/
curl.exe -s http://localhost:4321/api/v1/overview
```

Additional checks cover signing-secret markers in the browser bundle, the API's
opt-in write endpoints, and browser layouts across widths, themes, and languages.

## Risks and assumptions

- `web/dist` is generated. The dashboard requires an Astro build. Go builds independently.
- `Intl.NumberFormat` formats `amount_minor` divided by 100 for two-decimal currencies
  such as USD and EUR. The fallback shows the minor units and currency code.
- The local test volume contains thousands of charges, so pagination and filters were
  included from the start.
- The CSP allows `unsafe-inline` for scripts because Astro injects its island runtime.
  The dashboard handles dynamic data as JSON. Svelte escapes it by default.

## Out of scope

- Starting loadgen from the UI. The UI displays reports submitted by the CLI.
- Multi-user authentication or public deployment.
- Direct writes to charges or the ledger from the UI.
