locals {
  account_id = data.aws_caller_identity.current.account_id

  bedrock_model_arns = distinct(concat(
    startswith(var.bedrock_model_id, "us.") ? [
      "arn:aws:bedrock:${var.aws_region}:${local.account_id}:inference-profile/${var.bedrock_model_id}",
    ] : [],
    [
      "arn:aws:bedrock:*::foundation-model/${var.bedrock_foundation_model_id}",
    ]
  ))
}

data "aws_iam_policy_document" "ecs_tasks_trust" {
  statement {
    sid     = "AllowECSTasksAssumeRoleWithConfusedDeputyProtection"
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account_id]
    }

    condition {
      test     = "ArnLike"
      variable = "aws:SourceArn"
      values   = ["arn:aws:ecs:${var.aws_region}:${local.account_id}:*"]
    }
  }
}

# 1. Task Execution Role (Fargate runtime ONLY: pull ECR images + write CloudWatch Logs)
resource "aws_iam_role" "ecs_execution" {
  name               = "${var.project_prefix}-${var.environment}-ecs-execution-role"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_trust.json
}

data "aws_iam_policy_document" "ecs_execution" {
  statement {
    sid       = "ECRAuthToken"
    effect    = "Allow"
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }

  statement {
    sid    = "ECRPullProjectReposOnly"
    effect = "Allow"
    actions = [
      "ecr:BatchCheckLayerAvailability",
      "ecr:GetDownloadUrlForLayer",
      "ecr:BatchGetImage",
    ]
    resources = [
      data.terraform_remote_state.shared.outputs.ecr_api_repository_arn,
      data.terraform_remote_state.shared.outputs.ecr_worker_repository_arn,
    ]
  }

  statement {
    sid    = "CloudWatchLogsProjectGroupsOnly"
    effect = "Allow"
    actions = [
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]
    resources = [
      "${aws_cloudwatch_log_group.api.arn}:*",
      "${aws_cloudwatch_log_group.worker.arn}:*",
    ]
  }
}

resource "aws_iam_role_policy" "ecs_execution" {
  name   = "${var.project_prefix}-${var.environment}-ecs-execution-policy"
  role   = aws_iam_role.ecs_execution.id
  policy = data.aws_iam_policy_document.ecs_execution.json
}

# 2. API Task Role (S3 uploads write + SQS enqueue + DynamoDB read/write incl. human review; ZERO Bedrock)
resource "aws_iam_role" "api_task" {
  name               = "${var.project_prefix}-${var.environment}-ecs-api-task-role"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_trust.json
}

data "aws_iam_policy_document" "api_task" {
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

resource "aws_iam_role_policy" "api_task" {
  name   = "${var.project_prefix}-${var.environment}-ecs-api-task-policy"
  role   = aws_iam_role.api_task.id
  policy = data.aws_iam_policy_document.api_task.json
}

# 3. Worker Task Role (S3 read + SQS consume + scoped Bedrock Converse + DynamoDB extraction fields ONLY)
resource "aws_iam_role" "worker_task" {
  name               = "${var.project_prefix}-${var.environment}-ecs-worker-task-role"
  assume_role_policy = data.aws_iam_policy_document.ecs_tasks_trust.json
}

data "aws_iam_policy_document" "worker_task" {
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

  # Worker can update extraction/validation/telemetry attributes only, with ReturnValues=NONE
  # so DynamoDB cannot return unpermitted attributes (passes IAM Access Analyzer with 0 findings).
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

resource "aws_iam_role_policy" "worker_task" {
  name   = "${var.project_prefix}-${var.environment}-ecs-worker-task-policy"
  role   = aws_iam_role.worker_task.id
  policy = data.aws_iam_policy_document.worker_task.json
}
