# 10 — Bug and risk remediation plan

> All 18 items were fixed. Verification included builds, vet, formatting, and unit
> tests for both build tags, integration tests against Compose PostgreSQL, and
> `docker compose config --quiet`. The plan did not record a loadgen comparison
> that counted jobs per worker (BUG-01) or a shutdown run with slow jobs (BUG-11).

## Objective

Resolve the bugs and risks found after tasks 1–9. The items are grouped by severity
and record the evidence, fixes, and verification. References describe the project
at the time of review.

## Baseline verification

- `go build ./...` passed.
- `go build -tags naive ./...` passed.
- `go vet ./...` passed.
- `gofmt -l .` returned no output.
- `go test -count=1 ./...` passed.
- `go test -count=1 -tags naive ./...` passed.
- PostgreSQL integration tests were outside the baseline run.

Keep the guarded safeguards intact. Apply behavior changes to both implementations
and build with and without `-tags naive` as specified in [AGENTS.md](../AGENTS.md).

## Phase 1 — Correctness and comparison validity (high severity)

### [x] BUG-01 — Both routes share a River queue and loadgen starts `app`

- Evidence: `loadgen` had `depends_on: app` in `docker-compose.yml`. The two
  services shared a database and a single `default` queue.
- Fix: Added `WORKER_QUEUE` to configuration, `.env.example`, and Compose.
  `app` uses `default` and `app-naive` uses `naive`. The handler and worker
  use the configured queue. Loadgen selects its target through `LOADGEN_TARGET`,
  so the dependency on `app` was removed.
- Verification: `docker compose config --quiet` passed. A comparison that counts
  jobs per worker remained unverified in this plan.

### [x] BUG-02 — The naive route still locks charges

- Fix: Added `ReadCharge` to `guard.Guard`. Guarded uses `GetForUpdateTx`
  (`SELECT ... FOR UPDATE`). Naive reads through `GetTx` without locking.
- Verification: Guard package tests passed with and without `-tags naive`.

### [x] BUG-03 — Late events remain unresolved

- Fix (option 2): The `reconcile` command calls `reconcile.ResolveLateEvents`,
  which sets `resolved_at` on each late event and leaves the ledger untouched.
  Divergence is captured in the reconciliation report.
- Verification: `TestResolveLateEvents_ResolvesAllUnresolved` (integration).

## Phase 2 — Domain and data integrity (medium severity)

### [x] BUG-04 — Idempotency race in TX2

- Fix: After `LockCharge`, reread the event and check `applied_at` again before applying it.

### [x] BUG-05 — Each event overwrites `charges.amount_minor`

- Fix: `charges` preserves the original amount and currency set by
  `payment.created`. The ledger entry records the movement amount. See the README.
- Verification: `TestWorker_RefundAmountDoesNotOverwriteChargeAmount` (integration).

### [x] BUG-06 — Export checksum has no agreed canonical format

- Fix: The checksum is the hex-encoded SHA-256 of the raw bytes of the `charges`
  value as it appears in the file. See the README for the format.
- Verification: `TestChecksum_AcceptsNonCanonicalFormatting`.

### [x] BUG-07 — Ordering watermark has one-second resolution

- Fix: Documented the limit in the README and covered it with a test. Events
  signed in the same second apply in arrival order. Earlier timestamps are late.
- Verification: `TestWorker_SameSecondEventsApplyInArrivalOrder` (integration).

### [x] BUG-08 — `computeReport` omits currency comparisons

- Fix: Added `currency_mismatch` to `HasDiffs`, the tests, and the README.
- Verification: `TestComputeReport_DetectsCurrencyMismatch`.

## Phase 3 — Operational resilience and cleanup (low severity)

### [x] BUG-09 — Subcommand config depends on service-only variables

- Fix: `LoadWithoutSecret` validates only `DATABASE_URL` and logging settings,
  leaving `SIGNATURE_TOLERANCE` and `HTTP_ADDR` to the serving command.
- Verification: `TestLoadWithoutSecret_IgnoresServiceOnlyVariables`.

### [x] BUG-10 — Rollback uses the request context

- Fix: Rollback uses `context.WithoutCancel(ctx)`.

### [x] BUG-11 — `riverClient.Stop` has no timeout

- Fix: `Stop` runs under `context.WithTimeout(..., shutdownTimeout)`.

### [x] BUG-12 — `statusRecorder.WriteHeader` overwrites the status

- Fix: Only the first `WriteHeader` call counts.
- Verification: `TestLogging_FirstWriteHeaderWins`.

### [x] BUG-13 — Loadgen ignores errors

- Fix: An HTTP 200 with a non-JSON body counts as `other`. Report write errors
  propagate to the caller.
- Verification: `TestSend_NonJSONBodyIsNotAccepted`.

### [x] BUG-14 — The handler stores unknown event types

- Decision: TX1 responds with HTTP 400 before persisting an unknown event type.
  The worker retains the check as defense in depth.
- Verification: `TestDecodePayload_RejectsUnknownEventType`.

### [x] BUG-15 — An empty `charge_id` causes endless retries

- Fix: TX2 rejects the event, records a metric, and sets `applied_at`.
  The job ends with `river.JobCancel` to prevent further retries.
- Verification: `TestWorker_EmptyChargeIDIsRejectedNotRetried` (integration).

### [x] BUG-16 — Unused production methods

- Decision: Documented `AppendTx`, `SumByCharge`, `ListByState`, and
  `LatestExport` as operational APIs and retained them.

### [x] BUG-17 — `reconcile.Import` rejects an empty export

- Fix: `charges: []` is valid. `Diff` reports all local charges as `missing_remote`.
- Verification: `TestComputeReport_EmptyExportIsAllowed`.

### [x] BUG-18 — Loadgen concatenates `target + webhookPath`

- Fix: Trim the trailing `/` from the target.
- Verification: `TestRun_NormalizesTrailingSlashTarget` and `send` tests.

## Completion criteria per item

- Apply changes to both builds where applicable and compile with and without `-tags naive`.
- Pass `go build ./...`, `go build -tags naive ./...`, and `go vet ./...`.
  Confirm `gofmt -l .` has no output.
- Pass `go test ./...` and `go test -tags naive ./...`.
- Add a regression test. Document a real Compose run for changes that affect
  the database, Compose, or migrations.

## Notes

The fixes reused the existing schema and kept the guarded safeguards intact.
Verification used the existing tests and the regression cases listed above.
