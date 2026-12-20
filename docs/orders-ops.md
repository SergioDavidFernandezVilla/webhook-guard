# Orders operations console

The console adds a React and TypeScript interface to the Java 21 / Spring Boot
orders lab. Search an exact order ID to compare its PostgreSQL-backed source
status with its Kafka receipt in MongoDB, or inspect the latest 50 projected
receipts. An order can be queued, published or received. A missing projection
can indicate lag. The console provides read-only diagnostics, with no manual
retries or dead-letter queue inspection.

## Run locally

From the repository root:

```sh
docker compose -p wgops -f docker-compose.yml -f compose.orders.yml -f compose.ops.yml up -d --build ops
python3 bench/orders/ops_check.py
docker compose -p wgops -f docker-compose.yml -f compose.orders.yml -f compose.ops.yml down
```

Open [the console](http://127.0.0.1:18089/). The orders service is available at
`127.0.0.1:18087`. The isolated Compose project retains its data volumes when
stopped, and the test uses synthetic order IDs unique to each run. It can be
rerun against the same project. This single-broker lab uses an internal MongoDB
with no published host port and a loopback-only UI. The Compose file is
intended for local development.

## Delivery and recovery

PostgreSQL remains the source of truth. The Node.js service consumes
`wg.orders.v1` through its own Kafka consumer group. An atomic upsert keyed by
the order ID preserves the first projection and absorbs redelivery. The Kafka
handler finishes only after MongoDB acknowledges the write. During a temporary
MongoDB error it keeps the record pending and maintains Kafka heartbeats.
Restarting the consumer can replay an uncommitted record.

The projection stores the order ID, partition, Kafka offset and projection
time. Rebuilding a projection requires both a fresh MongoDB database and a
fresh Kafka consumer group configured with `fromBeginning`. The result is
limited to records still retained by Kafka. Configure `MONGO_DATABASE` and
`KAFKA_GROUP` together for an isolated rebuild. The projection timestamp
records processing time and changes in the rebuilt database. The source order
lookup uses the existing Spring Boot API and exposes publication and receipt
timestamps only.

## Verification

CI runs type-aware ESLint with zero warnings, TypeScript checking, a Vite
production build, and the Docker Compose integration test. The test checks
100 simultaneous identical HTTP requests, a conflicting payload, 100 further
duplicate deliveries sent directly to Kafka, recovery of 50 distinct orders
accepted while MongoDB is stopped, and replay of those orders plus the
deduplicated receipt into a fresh database. Timing is for this local fixture.


## Recorded local run

| Scenario | Result |
| --- | --- |
| 100 concurrent identical HTTP requests | One HTTP 201 and 99 idempotent HTTP 200 responses |
| Conflicting HTTP payload | HTTP 409 |
| 100 extra Kafka deliveries | One MongoDB receipt, with the initial offset and timestamp preserved |
| MongoDB restart | 50/50 buffered orders projected in 3.15 s from restart |
| Kafka replay into a fresh database | 51/51 scenario orders rebuilt in 1.23 s from launch |

Times reflect a single Docker Desktop run. The replay also reads other
retained events in the local topic, while the assertion counts the IDs
from this scenario.

## Codex implementation record

The maintainer requested a local operations console with React, TypeScript,
MongoDB and CI static analysis, with duplicate and recovery evidence.
Codex was tasked with the implementation, test harness, CI and English
documentation. The constraints were a read-only interface, the existing
PostgreSQL ledger and Kafka topic as inputs, and no AWS activity.

Acceptance criteria were one MongoDB receipt after duplicate HTTP and Kafka
deliveries, projection recovery after stopping MongoDB, a clean replay into
an empty read model, and a passing lint and build. A type-aware ESLint finding
led to explicit string conversion for URL parameters and an intact Kafka
heartbeat receiver. The integration run also exposed two test assumptions:
the console can become ready before Spring Boot accepts requests, and a Kafka
partition that has never received a record reports a blank consumer offset.
The assertions were adjusted to wait for both services and recognize
genuinely empty partitions.

The review trail is the pull request and its checks. A human reviewer should
validate operational requirements before any use beyond the local lab.
