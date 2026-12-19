terraform {
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 6.0"
    }
  }
}
provider "aws" {
  region  = "us-east-1"
  profile = "webhook-guard-lab"
  default_tags {
    tags = { Project = "webhook-guard-lab", Lifecycle = "temporary" }
  }
}
variable "operator_cidr" { type = string }
data "aws_vpc" "default" { default = true }
data "aws_subnets" "default" {
  filter {
    name   = "availability-zone"
    values = ["us-east-1a", "us-east-1b", "us-east-1c", "us-east-1d", "us-east-1f"]
  }
  filter {
    name   = "vpc-id"
    values = [data.aws_vpc.default.id]
  }
  filter {
    name   = "default-for-az"
    values = ["true"]
  }
}
locals {
  name = "webhook-guard-lab"
  policies = {
    cluster = "AmazonEKSClusterPolicy"
    worker  = "AmazonEKSWorkerNodePolicy"
    cni     = "AmazonEKS_CNI_Policy"
    ecr     = "AmazonEC2ContainerRegistryPullOnly"
  }
}
resource "aws_iam_role" "cluster" {
  name_prefix = "wg-lab-eks-"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "eks.amazonaws.com" } }]
  })
}
resource "aws_iam_role" "node" {
  name_prefix = "wg-lab-node-"
  assume_role_policy = jsonencode({
    Version   = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole", Principal = { Service = "ec2.amazonaws.com" } }]
  })
}
resource "aws_iam_role_policy_attachment" "managed" {
  for_each   = local.policies
  role       = each.key == "cluster" ? aws_iam_role.cluster.name : aws_iam_role.node.name
  policy_arn = "arn:aws:iam::aws:policy/${each.value}"
}
resource "aws_eks_cluster" "lab" {
  name     = local.name
  role_arn = aws_iam_role.cluster.arn
  upgrade_policy {
    support_type = "STANDARD"
  }
  access_config {
    authentication_mode                         = "API"
    bootstrap_cluster_creator_admin_permissions = true
  }
  vpc_config {
    subnet_ids              = data.aws_subnets.default.ids
    endpoint_private_access = true
    endpoint_public_access  = true
    public_access_cidrs     = [var.operator_cidr]
  }
  depends_on = [aws_iam_role_policy_attachment.managed]
}
resource "aws_eks_node_group" "lab" {
  cluster_name    = aws_eks_cluster.lab.name
  node_group_name = "workers"
  node_role_arn   = aws_iam_role.node.arn
  subnet_ids      = data.aws_subnets.default.ids
  instance_types  = ["t3.medium"]
  ami_type        = "AL2023_x86_64_STANDARD"
  disk_size       = 20
  scaling_config {
    min_size     = 2
    max_size     = 2
    desired_size = 2
  }
  depends_on = [aws_iam_role_policy_attachment.managed]
}
resource "aws_ecr_repository" "orders" {
  name                 = local.name
  image_tag_mutability = "IMMUTABLE"
  force_delete         = true
}
output "repository_url" { value = aws_ecr_repository.orders.repository_url }
