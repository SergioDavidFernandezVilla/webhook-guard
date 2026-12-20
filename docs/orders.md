# Orders service and recovery lab

Java 21, Spring Boot 3.5.8, PostgreSQL 17 and Kafka 3.9.1. The existing Go
webhook processor owns the ledger. This internal service accepts order IDs that
correspond to charge IDs. GET counts ledger rows matching ID, currency and amount.
This count does not establish settlement. The service never writes to the ledger.

POST /orders takes `{"id":"demo-1","amountMinor":1200,"currency":"USD"}`.
A new order and its outbox row commit together (201). Same payload replays return
200, conflicting reuse returns 409 and invalid IDs, amounts or currency codes return 400.
GET /orders/demo-1 exposes publication and receipt timestamps. Unknown IDs return 404.

Relays claim up to 100 pending rows with FOR UPDATE SKIP LOCKED. The Kafka key
and value are the order ID. All broker acknowledgements must complete before
marking rows published. A crash between acknowledgement and SQL commit can cause
redelivery. The consumer inserts up to 250 receipts per transaction using a unique
order ID and ON CONFLICT DO NOTHING. Offsets follow the SQL commit. Delivery is
at least once. Monitor consumer lag and oldest pending row. Persistent invalid
records can block a batch and require operator intervention. Only allow trusted
producers. Keep this unauthenticated service private behind access controls.

## Local experiment, 2026-12-18

Windows host and Docker Desktop, one application container, one Kafka KRaft broker,
three partitions and PostgreSQL on the same host. Python 3.14 client on loopback,
20 workers with persistent connections, 200 warm-up orders, then three bursts
of 2,000 distinct orders per variant. Each burst drains before the next begins.
HTTP percentiles are nearest rank, measured through response body read. The drain
clock starts before the first POST and includes SQL verification via Compose
polling with 250 ms sleeps. It measures a batch, not per-event latency.

| Metric | Per-record consumer | Batch consumer |
| --- | ---: | ---: |
| HTTP 201 | 6,000/6,000 | 6,000/6,000 |
| Median HTTP requests/s across bursts | 1,629.83 | 1,690.96 |
| HTTP p95 range, ms | 15.57–20.07 | 15.42–17.93 |
| HTTP p99 range, ms | 19.53–25.30 | 17.68–33.64 |
| Median seconds through verified receipt of 2,000 orders | 8.672 | 1.422 |
| Restart command to 200 verified receipts, seconds | 51.297 | 23.660 |

Median batch completion fell 83.6%. The slowest HTTP p99 increased. These short
local runs cannot predict sustained capacity or cloud latency. The baseline is
the first Java implementation, not the Go webhook endpoint. It used a single
record listener, record acknowledgements, individual inserts and Kafka default
session settings. The second run also enabled JDBC batch rewriting and a 15 s
consumer session timeout with 3 s heartbeats. Recovery includes broker health
checks, JVM startup and group rebalancing. One fault trial per configuration
does not isolate individual changes or establish an SLA.

In each trial, 1,000 concurrent-client requests sharing one ID yielded one 201,
999 responses with 200 and one receipt. Conflicting amounts returned 409.
After stopping Kafka, all 200 requests committed, none published. The harness
then killed Java with SIGKILL and started both services. All 200 IDs reached
the inbox. PostgreSQL stayed running. Counts in the JSON files are orders,
outbox rows, published rows and inbox rows for the same run prefix.

[Baseline](orders-baseline.json) · [Batch run](orders-run.json) · [Pod replacement](orders-pods.json)

## Reproduce on a disposable local Docker context

Use Compose with !override support and project name wgbench6 exclusively for
this lab. Start from the repository root with the demo defaults. Keep other
consumers off this topic. The fault flag stops Kafka and kills the orders process.

```sh
docker compose -p wgbench6 -f docker-compose.yml -f compose.orders.yml up -d --build orders
python bench/orders/run.py --fault
docker compose -p wgbench6 -f docker-compose.yml -f compose.orders.yml stop orders
```

For the separate Kubernetes trial use Kind 0.30.0 with Kubernetes 1.34.0.
Create cluster wgbench6 with kubeconfig ../wgbench6.config, load wg-orders:local
with kind load docker-image and attach wgbench6-control-plane to wgbench6_default.
Provide the orders-runtime Secret with the four Spring settings in compose.orders.yml.
For this local topology only, add pod hostAliases for postgres and kafka with
their current Compose network IPs before applying deploy/orders/app.yaml.
Wait for both replicas to become ready and run `python bench/orders/pods.py`.
It deletes one lab pod with normal termination. Replacement took 6.677 s with
at least one ready pod at each sample. This does not measure request availability.
After replacement a forwarded POST returned 201 and GET confirmed a receipt.
Replaying 100 additional copies of that ID through kafka-console-producer with
identical keys and values yielded zero lag across three partitions and one
unchanged receipt (2026-12-18 23:12:46.345053 UTC). No node failure was tested.

## Related measured runs

This page records the original development lab. The later
[Grafana k6 run](orders-k6.md) repeated local load and recovery with a different
client. The [AWS EKS report](orders-aws.md) records a separate cloud experiment.
Its infrastructure was deleted after testing. Keep results and network paths
separate when comparing measurements.

## AWS delivery prerequisites

The orders workflow tests Compose on PRs and main. Manual dispatch from main
also transfers the tested image to a production job, authenticates using GitHub
OIDC, pushes to ECR and deploys by digest to EKS. Configure required reviewers
and main-only branch restrictions for the production environment before enabling.
Set AWS_REGION, EKS_CLUSTER, ECR_REPO, ORDERS_NAMESPACE and ORDERS_ROLE_ARN.
Restrict the role trust to this repository's production environment and the
sts.amazonaws.com audience. Grant ECR push/describe, EKS describe and namespace
permissions for the Deployment, Service and PDB. The runner needs API connectivity.

Supply an existing EKS cluster with amd64 nodes, ECR repository, namespace,
network policies, private PostgreSQL (e.g. RDS) with Go migrations applied,
and Kafka (e.g. MSK) reachable from pods. Preapply orders/src/main/resources/schema.sql
using a migration role, set SPRING_SQL_INIT_MODE=never, grant application DML
on the three orders tables and SELECT on ledger_entries. Provision orders-runtime
outside Git with the datasource URL (TLS verification), username, password,
Kafka bootstrap addresses, broker authentication and TLS properties. Use
ORDERS_REPLICAS=3 with a suitable three-broker topic and min.insync.replicas=2.
The demo plaintext single broker is local only. Review image and dependency
patches before deployment. If rollout fails inspect events and roll back to the
previous known-good digest. The workflow in this section was not exercised for the AWS experiment. See the [AWS EKS benchmark](orders-aws.md) for the actual Terraform-based deployment and cleanup.

## CV wording

Built an idempotent Java 21/Spring Boot order API with PostgreSQL transactional
outbox and Kafka. Reduced median completion time for 2,000-order batches by 83.6%
in local load tests and recovered 200/200 queued orders after broker shutdown
and forced application termination.

Validated two-replica Kubernetes recovery on Kind and authored a GitHub Actions
CI/CD workflow targeting AWS ECR and EKS with OIDC.
