# Local Grafana k6 benchmark

Grafana k6 1.0.0 generated HTTP load from a container on the same Docker
network as the Spring Boot orders service, PostgreSQL and a single Kafka
broker. The run used synthetic orders, a 200-request warm-up and three
2,000-request bursts of distinct IDs with 20 virtual users.

| Metric | Result |
| --- | ---: |
| Distinct orders accepted and verified | 6,000 / 6,000 |
| Median throughput across three bursts | 1,719.02 requests/s |
| HTTP p95 range | 14.13 to 15.78 ms |
| HTTP p99 range | 15.96 to 22.15 ms |
| Median launch-to-verified-receipts time per 2,000 orders | 2.24 s |
| Repeated requests | 1,000 requests, one order and one receipt |
| Recovery | 200 / 200 orders in 21.891 s |

The launch-to-verification timer includes starting the k6 container and
polling PostgreSQL. The HTTP statistics come from k6. During the fault
test Kafka was stopped, and k6 submitted 200 requests. SQL confirmed the
orders and outbox rows were committed with no publications or receipts.
The harness then sent SIGKILL to Java and started both services. The recovery
timer starts at the Compose start command and ends at SQL verification.
These are local development measurements. The earlier EKS benchmark used
a different client and network path.

## Reproduce

Run from the repository root in a disposable Docker environment with the
following project name. The harness stops Kafka and kills Java in that project.
It does not remove volumes.

```sh
docker compose -p wgk6 -f docker-compose.yml -f compose.orders.yml up -d orders
# Wait until the orders HTTP health endpoint on port 18087 responds.
python bench/orders/k6_run.py
docker compose -p wgk6 -f docker-compose.yml -f compose.orders.yml stop
```

[k6 scenario](../bench/orders/k6.js) · [Raw results](orders-k6-run.json) · [AWS benchmark](orders-aws.md)
