# Local orders observability

This lab deploys the existing Java 21 / Spring Boot orders service onto a
dedicated two-replica kind workload. A Bash entry point drives Ansible, which
loads the local image, packages the existing SQL migrations and k6 scenario,
and reconciles the Helm release. It does not call a cloud API.

## Run

From the repository root on a machine with Docker, build the toolbox image and
ensure its Docker network exists. These examples use Bash.

```bash
docker build -t wg-observe-tools:local -f deploy/observability/toolbox.Dockerfile deploy/observability
docker network inspect kind >/dev/null 2>&1 || docker network create kind

run_lab() {
  docker run --rm --network kind -v /var/run/docker.sock:/var/run/docker.sock \
    --mount "type=bind,source=$PWD,target=/work,readonly" wg-observe-tools:local "$@"
}

run_lab up
run_lab verify --iterations 1000 --runs 3 --fault-orders 200
```

The toolbox uses the local Docker socket to create and manage the named
`wg-observe` cluster. Its Kubernetes context is scoped to that cluster. The
source bind mount is read-only. Ansible creates a runtime database credential
and does not print it. The other running kind clusters are outside the run's
scope.

- Orders API: [localhost:18287](http://127.0.0.1:18287/actuator/health/readiness)
- Grafana: [Orders dashboard](http://127.0.0.1:18300/d/wg-orders/webhook-guard-orders)

The host ports bind to loopback. Grafana is provisioned as a local anonymous
viewer. Kafka runs as a single broker with a persistent claim and a stable client Service IP. PostgreSQL also
has a persistent claim. The telemetry store is disposable. To pause without
discarding the generated data, run `docker stop wg-observe-control-plane`.
The `destroy` subcommand removes this entire dedicated cluster and its
synthetic data.

## Metrics and traces

The OpenTelemetry Java agent emits application metrics and traces over OTLP to
the Collector. Its Prometheus exporter serves the request histogram, and it
sends traces to Tempo. The Grafana dashboard provisions both data sources and
shows the orders HTTP p95, status rates and request rates by app instance.
The benchmark checks for a live POST metric in Prometheus, matching request
traces in Tempo and the provisioned Grafana dashboard. The k6 p95 measures
client-observed HTTP latency. The Grafana histogram estimates server-side
latency for its selected time range.

## Fault checks

- **Pod replacement.** Delete a ready orders pod and time how long Kubernetes
  takes to report two ready replicas again. Sample service readiness from
  outside the pods during recovery.
- **Kafka outage.** Scale the isolated broker to zero. Submit confirmed HTTP
  orders and verify the unpublished outbox count in PostgreSQL. Scale the
  broker back to one and time the interval until all fixture inbox receipts
  exist. Verify that Kafka's end offsets did not reset and that earlier inbox
  receipts remain present.

The p95 runs use a local in-cluster client and synthetic traffic. Each run
also verifies that every accepted order reached the inbox. The broker outage
measures recovery in a one-broker lab. It does not establish multi-broker
failover time or a production availability objective.
## Recorded local results

Three in-cluster k6 runs each submitted 1,000 synthetic orders with 20 virtual
users. All 3,000 accepted orders reached the PostgreSQL inbox.

| Measurement | Result |
| --- | --- |
| Median HTTP p95 across the three k6 runs | **67.644 ms** |
| Median HTTP throughput across runs | **1,064.02 requests/s** |
| HTTP failures during steady load | **0 / 3,000** |
| Replacement of one orders pod | **10.887 s** to two ready replicas, with at least one replica ready at every sample and 71/71 successful readiness HTTP samples |
| Kafka restart | **200/200** accepted orders had inbox receipts after **6.528 s** from scale-up |
| Pending work and Kafka persistence | 200 unpublished outbox entries at restart; Kafka end offsets advanced from 3,120 to 3,320 |
| Telemetry | Prometheus returned application POST counters, Tempo returned five matching traces in the bounded search, and Grafana returned the provisioned dashboard and both data sources |

Kafka recovery time starts at the scale-up request, after the 200 orders
have been accepted during the outage. Pod readiness samples measure
availability of the readiness endpoint during replacement. [Raw local
measurements](orders-observability-results.json).
