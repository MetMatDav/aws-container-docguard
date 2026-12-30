"""Static security, IAM least-privilege, and FinOps verification for infra/shared and infra/ecs."""

from __future__ import annotations

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SHARED_DIR = REPO_ROOT / "infra" / "shared"
ECS_DIR = REPO_ROOT / "infra" / "ecs"


def _read_all_tf(directory: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(directory.glob("*.tf")))


def test_shared_has_no_hourly_nat_gateway_and_has_free_gateway_endpoints() -> None:
    shared_tf = _read_all_tf(SHARED_DIR)
    assert 'resource "aws_nat_gateway"' not in shared_tf, (
        "NAT Gateway must live in ephemeral compute stacks, never in persistent infra/shared"
    )
    assert 'service_name      = "com.amazonaws.${var.aws_region}.s3"' in shared_tf
    assert 'service_name      = "com.amazonaws.${var.aws_region}.dynamodb"' in shared_tf
    assert 'vpc_endpoint_type = "Gateway"' in shared_tf


def test_shared_ecr_s3_sqs_ddb_hardening() -> None:
    ecr_tf = (SHARED_DIR / "ecr.tf").read_text(encoding="utf-8")
    data_tf = (SHARED_DIR / "data.tf").read_text(encoding="utf-8")

    assert 'image_tag_mutability = "IMMUTABLE"' in ecr_tf
    assert "scan_on_push = true" in ecr_tf
    assert "aws_ecr_lifecycle_policy" in ecr_tf
    assert "sinceImagePulled" not in ecr_tf

    assert "aws_s3_bucket_public_access_block" in data_tf
    assert "aws_s3_bucket_versioning" in data_tf
    assert "aws_sqs_queue_policy" in data_tf
    assert 'variable = "aws:SecureTransport"' in data_tf
    assert 'billing_mode = "PAY_PER_REQUEST"' in data_tf
    assert 'name            = "status-created_at-index"' in data_tf
    assert "maxReceiveCount     = 3" in data_tf
    assert "stream_enabled   = true" in data_tf
    assert "enabled = true" in data_tf.split("point_in_time_recovery")[1]


def test_ecs_network_isolates_worker_and_owns_ephemeral_nat() -> None:
    net_tf = (ECS_DIR / "network.tf").read_text(encoding="utf-8")

    assert 'resource "aws_nat_gateway" "lab"' in net_tf
    assert "aws_vpc_security_group_ingress_rule" in net_tf
    # Worker SG must have zero ingress rules.
    assert "security_group_id = aws_security_group.worker.id" in net_tf
    assert 'ingress_rule" "worker' not in net_tf
    assert "referenced_security_group_id = aws_security_group.worker.id" not in net_tf


def test_ecs_iam_enforces_least_privilege_and_confused_deputy_guards() -> None:
    iam_tf = (ECS_DIR / "iam.tf").read_text(encoding="utf-8")

    assert 'variable = "aws:SourceAccount"' in iam_tf
    assert 'variable = "aws:SourceArn"' in iam_tf

    # Extract api_task policy block to verify zero Bedrock permissions and no unrestricted PutItem.
    api_policy_section = iam_tf.split('data "aws_iam_policy_document" "api_task"')[1].split(
        'resource "aws_iam_role_policy" "api_task"'
    )[0]
    assert "bedrock:" not in api_policy_section
    assert "dynamodb:PutItem" not in api_policy_section
    assert 'variable = "dynamodb:Attributes"' in api_policy_section
    assert '"extraction"' not in api_policy_section

    # Worker policy must scope cross-region inference profile + wildcard foundation model ARN,
    # and restrict DynamoDB UpdateItem attributes with ForAllValues + Null guard.
    worker_policy_section = iam_tf.split('data "aws_iam_policy_document" "worker_task"')[1]
    assert "bedrock:InvokeModel" in worker_policy_section
    assert "inference-profile/${var.bedrock_model_id}" in iam_tf
    assert "arn:aws:bedrock:*::foundation-model/${var.bedrock_foundation_model_id}" in iam_tf
    assert 'test     = "ForAllValues:StringEquals"' in worker_policy_section
    assert 'test     = "Null"' in worker_policy_section
    assert 'variable = "dynamodb:Attributes"' in worker_policy_section
    assert 'variable = "dynamodb:ReturnValues"' in worker_policy_section
    assert '"lease_expires_at"' in worker_policy_section
    assert '"lease_token"' in worker_policy_section
    assert '"reviewed_at"' not in worker_policy_section
    assert '"reviewer_notes"' not in worker_policy_section


def test_ecs_compute_hardening_and_spot_autoscaling_to_zero() -> None:
    ecs_tf = (ECS_DIR / "ecs.tf").read_text(encoding="utf-8")
    asg_tf = (ECS_DIR / "autoscaling.tf").read_text(encoding="utf-8")
    var_tf = (ECS_DIR / "variables.tf").read_text(encoding="utf-8")

    assert ecs_tf.count("readonlyRootFilesystem = true") == 2
    assert ecs_tf.count("assign_public_ip = false") == 2
    assert ecs_tf.count('drop = ["ALL"]') == 2
    assert 'capacity_provider = "FARGATE"' in ecs_tf
    assert 'capacity_provider = "FARGATE_SPOT"' in ecs_tf
    assert "stopTimeout            = 60" in ecs_tf
    assert "BEDROCK_MAX_TOKENS" in ecs_tf

    assert 'policy_type        = "StepScaling"' in asg_tf
    assert 'expression  = "m1 + m2"' in asg_tf
    assert 'metric_name = "ApproximateNumberOfMessagesVisible"' in asg_tf
    assert 'metric_name = "ApproximateNumberOfMessagesNotVisible"' in asg_tf
    assert 'lower(var.image_tag) != "latest"' in var_tf
