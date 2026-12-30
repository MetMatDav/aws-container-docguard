locals {
  account_id  = data.aws_caller_identity.current.account_id
  cluster_arn = "arn:aws:eks:${var.aws_region}:${local.account_id}:cluster/${local.cluster_name}"

  bedrock_model_arns = distinct(concat(
    startswith(var.bedrock_model_id, "us.") ? [
      "arn:aws:bedrock:${var.aws_region}:${local.account_id}:inference-profile/${var.bedrock_model_id}",
    ] : [],
    [
      "arn:aws:bedrock:*::foundation-model/${var.bedrock_foundation_model_id}",
    ]
  ))
}

# ---------------------------------------------------------------------------
# 1. EKS Auto Mode Cluster Role
# ---------------------------------------------------------------------------
data "aws_iam_policy_document" "eks_cluster_trust" {
  statement {
    sid     = "AllowEKSClusterAssumeAndTagSession"
    effect  = "Allow"
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["eks.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_iam_role" "eks_cluster" {
  name               = "${var.project_prefix}-${var.environment}-eks-cluster-role"
  assume_role_policy = data.aws_iam_policy_document.eks_cluster_trust.json
}

locals {
  eks_cluster_managed_policies = [
    "arn:aws:iam::aws:policy/AmazonEKSClusterPolicy",
    "arn:aws:iam::aws:policy/AmazonEKSComputePolicy",
    "arn:aws:iam::aws:policy/AmazonEKSBlockStoragePolicy",
    "arn:aws:iam::aws:policy/AmazonEKSLoadBalancingPolicy",
    "arn:aws:iam::aws:policy/AmazonEKSNetworkingPolicy",
  ]
}

resource "aws_iam_role_policy_attachment" "eks_cluster" {
  for_each = toset(local.eks_cluster_managed_policies)

  role       = aws_iam_role.eks_cluster.name
  policy_arn = each.value
}

# ---------------------------------------------------------------------------
# 2. EKS Auto Mode Node Role (minimal node permissions + ECR pull-only)
# ---------------------------------------------------------------------------
data "aws_iam_policy_document" "eks_node_trust" {
  statement {
    sid     = "AllowEC2NodeAssumeRole"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }
  }
}

resource "aws_iam_role" "eks_node" {
  name               = "${var.project_prefix}-${var.environment}-eks-node-role"
  assume_role_policy = data.aws_iam_policy_document.eks_node_trust.json
}

locals {
  eks_node_managed_policies = [
    "arn:aws:iam::aws:policy/AmazonEKSWorkerNodeMinimalPolicy",
    "arn:aws:iam::aws:policy/AmazonEC2ContainerRegistryPullOnly",
  ]
}

resource "aws_iam_role_policy_attachment" "eks_node" {
  for_each = toset(local.eks_node_managed_policies)

  role       = aws_iam_role.eks_node.name
  policy_arn = each.value
}

# ---------------------------------------------------------------------------
# 3. Shared EKS Pod Identity Trust Policy (confused-deputy protected)
# ---------------------------------------------------------------------------
data "aws_iam_policy_document" "pod_identity_trust" {
  statement {
    sid     = "AllowEksAuthToAssumeRoleForPodIdentity"
    effect  = "Allow"
    actions = ["sts:AssumeRole", "sts:TagSession"]

    principals {
      type        = "Service"
      identifiers = ["pods.eks.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }

    condition {
      test     = "ArnEquals"
      variable = "aws:SourceArn"
      values   = [local.cluster_arn]
    }
  }
}

# ---------------------------------------------------------------------------
# 4. API Pod Identity Role (S3 write + SQS send + DynamoDB incl. human review; ZERO Bedrock)
# ---------------------------------------------------------------------------
resource "aws_iam_role" "api_pod" {
  name               = "${var.project_prefix}-${var.environment}-eks-api-role"
  assume_role_policy = data.aws_iam_policy_document.pod_identity_trust.json
}

data "aws_iam_policy_document" "api_pod" {
  statement {
    sid    = "S3UploadPdfsOnly"
    effect = "Allow"
    actions = [
      "s3:PutObject",
      "s3:AbortMultipartUpload",
    ]
    resources = [
      "${data.terraform_remote_state.shared.outputs.s3_bucket_arn}/uploads/*",
    ]
  }

  statement {
    sid       = "SQSEnqueueJobsOnly"
    effect    = "Allow"
    actions   = ["sqs:SendMessage"]
    resources = [data.terraform_remote_state.shared.outputs.sqs_queue_arn]
  }

  statement {
    sid    = "DynamoDBApiReadJobs"
    effect = "Allow"
    actions = [
      "dynamodb:GetItem",
      "dynamodb:Query",
      "dynamodb:Scan",
    ]
    resources = [
      data.terraform_remote_state.shared.outputs.ddb_table_arn,
      "${data.terraform_remote_state.shared.outputs.ddb_table_arn}/index/status-created_at-index",
    ]
  }

  # Use attribute-scoped UpdateItem (no PutItem) so api cannot overwrite or wipe
  # worker-owned extraction, validation, telemetry, error_message, or lease attributes.
  statement {
    sid       = "DynamoDBApiWriteIngestionAndHumanReviewFieldsOnly"
    effect    = "Allow"
    actions   = ["dynamodb:UpdateItem"]
    resources = [data.terraform_remote_state.shared.outputs.ddb_table_arn]

    condition {
      test     = "ForAllValues:StringEquals"
      variable = "dynamodb:Attributes"
      values = [
        "job_id",
        "status",
        "filename",
        "s3_key",
        "sha256",
        "size_bytes",
        "page_count",
        "created_at",
        "updated_at",
        "submitted_by",
        "reviewed_at",
        "reviewer_notes",
        "reviewed_by",
      ]
    }

    condition {
      test     = "Null"
      variable = "dynamodb:Attributes"
      values   = ["false"]
    }

    condition {
      test     = "StringEqualsIfExists"
      variable = "dynamodb:ReturnValues"
      values   = ["NONE", "UPDATED_NEW"]
    }
  }
}

resource "aws_iam_role_policy" "api_pod" {
  name   = "${var.project_prefix}-${var.environment}-eks-api-policy"
  role   = aws_iam_role.api_pod.id
  policy = data.aws_iam_policy_document.api_pod.json
}

# ---------------------------------------------------------------------------
# 5. Worker Pod Identity Role (S3 read + SQS consume + scoped Bedrock + DDB extraction fields only)
# ---------------------------------------------------------------------------
resource "aws_iam_role" "worker_pod" {
  name               = "${var.project_prefix}-${var.environment}-eks-worker-role"
  assume_role_policy = data.aws_iam_policy_document.pod_identity_trust.json
}

data "aws_iam_policy_document" "worker_pod" {
  statement {
    sid       = "S3ReadUploadedPdfsOnly"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${data.terraform_remote_state.shared.outputs.s3_bucket_arn}/uploads/*"]
  }

  statement {
    sid    = "SQSConsumeJobsOnly"
    effect = "Allow"
    actions = [
      "sqs:ReceiveMessage",
      "sqs:DeleteMessage",
      "sqs:GetQueueAttributes",
      "sqs:ChangeMessageVisibility",
    ]
    resources = [data.terraform_remote_state.shared.outputs.sqs_queue_arn]
  }

  statement {
    sid       = "BedrockConverseScopedModelOnly"
    effect    = "Allow"
    actions   = ["bedrock:InvokeModel"]
    resources = local.bedrock_model_arns
  }

  statement {
    sid       = "DynamoDBWorkerReadJob"
    effect    = "Allow"
    actions   = ["dynamodb:GetItem"]
    resources = [data.terraform_remote_state.shared.outputs.ddb_table_arn]
  }

  statement {
    sid       = "DynamoDBWorkerUpdateExtractionFieldsOnly"
    effect    = "Allow"
    actions   = ["dynamodb:UpdateItem"]
    resources = [data.terraform_remote_state.shared.outputs.ddb_table_arn]

    condition {
      test     = "ForAllValues:StringEquals"
      variable = "dynamodb:Attributes"
      values = [
        "job_id",
        "status",
        "updated_at",
        "lease_expires_at",
        "lease_token",
        "extraction",
        "validation",
        "telemetry",
        "error_message",
      ]
    }

    condition {
      test     = "Null"
      variable = "dynamodb:Attributes"
      values   = ["false"]
    }

    condition {
      test     = "StringEqualsIfExists"
      variable = "dynamodb:ReturnValues"
      values   = ["NONE", "UPDATED_NEW"]
    }
  }
}

resource "aws_iam_role_policy" "worker_pod" {
  name   = "${var.project_prefix}-${var.environment}-eks-worker-policy"
  role   = aws_iam_role.worker_pod.id
  policy = data.aws_iam_policy_document.worker_pod.json
}

# ---------------------------------------------------------------------------
# 6. KEDA Operator Pod Identity Role (read SQS queue depth ONLY)
# ---------------------------------------------------------------------------
resource "aws_iam_role" "keda_operator" {
  name               = "${var.project_prefix}-${var.environment}-eks-keda-role"
  assume_role_policy = data.aws_iam_policy_document.pod_identity_trust.json
}

data "aws_iam_policy_document" "keda_operator" {
  statement {
    sid       = "SQSReadQueueDepthOnly"
    effect    = "Allow"
    actions   = ["sqs:GetQueueAttributes"]
    resources = [data.terraform_remote_state.shared.outputs.sqs_queue_arn]
  }
}

resource "aws_iam_role_policy" "keda_operator" {
  name   = "${var.project_prefix}-${var.environment}-eks-keda-policy"
  role   = aws_iam_role.keda_operator.id
  policy = data.aws_iam_policy_document.keda_operator.json
}
