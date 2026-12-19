# Temporary EKS benchmark infrastructure

This Terraform stack creates a standard-support EKS cluster, a two-node managed
EC2 group, the required IAM roles, and a private ECR repository. It uses the
default VPC in N. Virginia and selects default subnets only in availability
zones suitable for the tested account. Review the zone list for other accounts.
The worker subnets must assign public IPv4 addresses. The public Kubernetes API
endpoint accepts traffic from the operator CIDR. The private endpoint serves
the nodes. The app itself uses a ClusterIP Service.

Set up an AWS CLI SSO profile named webhook-guard-lab. Set TF_VAR_operator_cidr
to the operator's public IP with a /32 mask. Run terraform init, validate and
plan. Inspect the plan before applying. Keep Terraform state and the kubeconfig
outside the repository. Schedule teardown before provisioning and run terraform
destroy as soon as the benchmark finishes. Check EKS, ECR, EC2 and EBS afterward.
Both the cluster and nodes continue billing during provisioning and teardown.

This stack targets isolated tests with synthetic data. The ECR repository
is configured for deletion with its benchmark image during cleanup. Do not
reuse its name for persisted images or import resources from other workloads.

For the benchmark, publish orders/Dockerfile to ECR and resolve the image
digest. Write the temporary EKS kubeconfig outside the repository with context
webhook-guard-lab. Then run these commands from the repository root with the
same SSO profile active.

```sh
python bench/orders/aws_setup.py <ecr-image-uri-by-digest>
WG_LAB_OUTPUT=/absolute/path/to/scratch python bench/orders/aws_run.py
```

Use an existing writable scratch directory and a free local port 18087.
The setup script creates a dedicated namespace and configures ephemeral
PostgreSQL and Kafka pods for the workload. The benchmark deliberately
stops the broker and the Spring Boot Deployment and deletes one restored
pod to measure replacement. Keep the harness pointed at the disposable
cluster for these operations.
