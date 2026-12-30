"""Static security, IAM least-privilege, and FinOps verification for infra/eks."""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
EKS_DIR = REPO_ROOT / "infra" / "eks"
SPOT_NODEPOOL_PATH = REPO_ROOT / "k8s" / "overlays" / "eks" / "spot-nodepool.yaml"


def test_eks_network_owns_ephemeral_nat_and_subnet_tags() -> None:
    net_tf = (EKS_DIR / "network.tf").read_text(encoding="utf-8")
    assert 'resource "aws_nat_gateway" "lab"' in net_tf
    assert 'resource "aws_route" "private_nat"' in net_tf
    assert 'resource "aws_ec2_tag" "subnet_cluster_shared"' in net_tf
    assert 'key         = "kubernetes.io/cluster/${local.cluster_name}"' in net_tf


def test_eks_cluster_enables_auto_mode_and_private_nodes() -> None:
    eks_tf = (EKS_DIR / "eks.tf").read_text(encoding="utf-8")
    assert "bootstrap_self_managed_addons = false" in eks_tf
    assert 'enabled_cluster_log_types     = ["api", "audit", "authenticator"]' in eks_tf
    assert 'authentication_mode                         = "API"' in eks_tf
    assert "private_subnet_ids" in eks_tf
    assert "public_access_cidrs     = var.allowed_ingress_cidrs" in eks_tf
    assert "compute_config {" in eks_tf
    assert "elastic_load_balancing {" in eks_tf
    assert "storage_config {" in eks_tf
    assert eks_tf.count("enabled       = true") + eks_tf.count("enabled = true") >= 3
    assert 'resource "aws_eks_pod_identity_association" "api"' in eks_tf
    assert 'resource "aws_eks_pod_identity_association" "worker"' in eks_tf
    assert 'resource "aws_eks_pod_identity_association" "keda"' in eks_tf


def test_eks_iam_enforces_pod_identity_least_privilege_and_confused_deputy_guards() -> None:
    iam_tf = (EKS_DIR / "iam.tf").read_text(encoding="utf-8")

    # Pod Identity trust requires AssumeRole + TagSession and confused-deputy conditions.
    assert 'identifiers = ["pods.eks.amazonaws.com"]' in iam_tf
    assert 'actions = ["sts:AssumeRole", "sts:TagSession"]' in iam_tf
    assert 'variable = "aws:SourceAccount"' in iam_tf
    assert 'variable = "aws:SourceArn"' in iam_tf

    # EKS Auto Mode minimal node policies.
    assert "AmazonEKSWorkerNodeMinimalPolicy" in iam_tf
    assert "AmazonEC2ContainerRegistryPullOnly" in iam_tf

    # API Pod role must have zero Bedrock permissions and no unrestricted PutItem.
    api_policy = iam_tf.split('data "aws_iam_policy_document" "api_pod"')[1].split(
        'resource "aws_iam_role_policy" "api_pod"'
    )[0]
    assert "bedrock:" not in api_policy
    assert "dynamodb:PutItem" not in api_policy
    assert 'variable = "dynamodb:Attributes"' in api_policy
    assert '"extraction"' not in api_policy

    # Worker Pod role must scope Bedrock and guard DynamoDB attributes (including lease fields).
    worker_policy = iam_tf.split('data "aws_iam_policy_document" "worker_pod"')[1].split(
        'resource "aws_iam_role_policy" "worker_pod"'
    )[0]
    assert "bedrock:InvokeModel" in worker_policy
    assert 'test     = "ForAllValues:StringEquals"' in worker_policy
    assert 'test     = "Null"' in worker_policy
    assert 'variable = "dynamodb:Attributes"' in worker_policy
    assert '"lease_expires_at"' in worker_policy
    assert '"lease_token"' in worker_policy
    assert '"reviewed_at"' not in worker_policy
    assert '"reviewer_notes"' not in worker_policy

    # KEDA role must only read SQS queue attributes (no receive/delete/send).
    keda_policy = iam_tf.split('data "aws_iam_policy_document" "keda_operator"')[1]
    assert '"sqs:GetQueueAttributes"' in keda_policy
    assert "sqs:ReceiveMessage" not in keda_policy
    assert "sqs:DeleteMessage" not in keda_policy
    assert "sqs:SendMessage" not in keda_policy


def test_eks_spot_nodepool_isolates_amd64_spot_workers_with_finops_limits() -> None:
    doc = yaml.safe_load(SPOT_NODEPOOL_PATH.read_text(encoding="utf-8"))
    assert doc["apiVersion"] == "karpenter.sh/v1"
    assert doc["kind"] == "NodePool"
    assert doc["metadata"]["name"] == "docguard-spot"

    spec = doc["spec"]
    assert spec["limits"]["cpu"] == "16"
    assert spec["limits"]["memory"] == "32Gi"
    assert spec["disruption"]["consolidationPolicy"] == "WhenEmpty"

    tmpl = spec["template"]["spec"]
    assert tmpl["nodeClassRef"] == {
        "group": "eks.amazonaws.com",
        "kind": "NodeClass",
        "name": "default",
    }
    assert any(
        t["key"] == "docguard.io/workload"
        and t["value"] == "spot-worker"
        and t["effect"] == "NoSchedule"
        for t in tmpl["taints"]
    )
    reqs = {r["key"]: r["values"] for r in tmpl["requirements"]}
    assert reqs["kubernetes.io/arch"] == ["amd64"]
    assert reqs["karpenter.sh/capacity-type"] == ["spot"]
