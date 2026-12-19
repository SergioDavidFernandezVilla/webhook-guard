# Webhook Guard on AWS EKS

Terraform created an EKS cluster in us-east-1, two t3.medium managed worker nodes
and a private ECR repository. The Spring Boot orders service ran with two replicas
from an immutable ECR digest. The test used PostgreSQL 17 and a single Kafka 3.9.1
broker as pods on the cluster. Kubernetes kept the service private.

| Metric | Observation |
|---|---:|
| HTTP orders accepted | 6,000 / 6,000 |
| HTTP requests/s, median of three bursts | 264.92 |
| HTTP p95 range across bursts | 86.76 to 135.76 ms |
| Median time through verification of 2,000 receipts | 8.850 s |
| Duplicate HTTP requests | 1,000 requests, one order and one receipt |
| Queued orders recovered | 200 / 200 |
| Kafka and app restart to receipt verification | 29.768 s |
| Kubernetes pod replacement to two ready replicas | 13.946 s |

The HTTP generator ran on the Windows workstation with 20 concurrent clients
over a kubectl port-forward to one pod. Throughput and latency include that
network path and do not represent in-cluster benchmark results. Each burst
had 2,000 unique IDs, was followed by SQL verification, and started after the
previous burst drained. AWS and local results used different network paths
and replica counts.

For the fault trial, the test scaled Kafka to zero, then accepted 200 new
orders and verified they were present in the PostgreSQL outbox and absent
from the inbox. It scaled the web deployment to zero before restoring the
broker and then the web deployment. PostgreSQL stayed up. This measured
outbox recovery across a broker replacement with ephemeral broker storage.
It did not test persistence for Kafka records from earlier bursts. The
separate replica trial deleted one pod and timed replacement.

The test used synthetic data. Terraform destroyed the dedicated infrastructure
and verified that its EKS cluster and ECR repository were absent at 2026-12-19T23:39:40.5363211+00:00.

[Raw observations](orders-aws-run.json) · [Terraform](../deploy/lab/main.tf)
