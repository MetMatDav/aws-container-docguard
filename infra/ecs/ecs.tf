resource "aws_cloudwatch_log_group" "api" {
  name              = "/ecs/${var.project_prefix}-${var.environment}-api"
  retention_in_days = var.log_retention_days
}

resource "aws_cloudwatch_log_group" "worker" {
  name              = "/ecs/${var.project_prefix}-${var.environment}-worker"
  retention_in_days = var.log_retention_days
}

resource "aws_ecs_cluster" "main" {
  name = "${var.project_prefix}-${var.environment}-ecs"

  setting {
    name  = "containerInsights"
    value = "disabled"
  }

  tags = {
    Name = "${var.project_prefix}-${var.environment}-ecs"
  }
}

resource "aws_ecs_cluster_capacity_providers" "main" {
  cluster_name = aws_ecs_cluster.main.name

  capacity_providers = ["FARGATE", "FARGATE_SPOT"]

  default_capacity_provider_strategy {
    capacity_provider = "FARGATE"
    weight            = 1
  }
}

resource "aws_ecs_task_definition" "api" {
  family                   = "${var.project_prefix}-${var.environment}-api"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = tostring(var.api_cpu)
  memory                   = tostring(var.api_memory)
  execution_role_arn       = aws_iam_role.ecs_execution.arn
  task_role_arn            = aws_iam_role.api_task.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  volume {
    name = "tmp"
  }

  container_definitions = jsonencode([
    {
      name                   = "api"
      image                  = "${data.terraform_remote_state.shared.outputs.ecr_api_repository_url}:${var.image_tag}"
      essential              = true
      readonlyRootFilesystem = true
      stopTimeout            = 30

      portMappings = [
        {
          containerPort = 8000
          protocol      = "tcp"
        }
      ]

      mountPoints = [
        {
          sourceVolume  = "tmp"
          containerPath = "/tmp"
          readOnly      = false
        }
      ]

      linuxParameters = {
        initProcessEnabled = true
        capabilities = {
          drop = ["ALL"]
        }
      }

      environment = [
        { name = "AWS_REGION", value = var.aws_region },
        { name = "DOCGUARD_S3_BUCKET", value = data.terraform_remote_state.shared.outputs.s3_bucket_name },
        { name = "DOCGUARD_SQS_QUEUE_URL", value = data.terraform_remote_state.shared.outputs.sqs_queue_url },
        { name = "DOCGUARD_DDB_TABLE", value = data.terraform_remote_state.shared.outputs.ddb_table_name },
        { name = "DOCGUARD_MAX_PDF_BYTES", value = "4718592" },
        { name = "DOCGUARD_MAX_PDF_PAGES", value = "20" },
      ]

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.api.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "ecs"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "api" {
  name                              = "${var.project_prefix}-${var.environment}-api"
  cluster                           = aws_ecs_cluster.main.id
  task_definition                   = aws_ecs_task_definition.api.arn
  desired_count                     = var.api_desired_count
  platform_version                  = "1.4.0"
  health_check_grace_period_seconds = 30
  enable_execute_command            = false

  capacity_provider_strategy {
    capacity_provider = "FARGATE"
    weight            = 1
    base              = 1
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = data.terraform_remote_state.shared.outputs.private_subnet_ids
    security_groups  = [aws_security_group.api.id]
    assign_public_ip = false
  }

  load_balancer {
    target_group_arn = aws_lb_target_group.api.arn
    container_name   = "api"
    container_port   = 8000
  }

  depends_on = [
    aws_lb_listener.http,
    aws_route.private_nat,
    aws_iam_role_policy.ecs_execution,
    aws_iam_role_policy.api_task,
  ]
}

resource "aws_ecs_task_definition" "worker" {
  family                   = "${var.project_prefix}-${var.environment}-worker"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  cpu                      = tostring(var.worker_cpu)
  memory                   = tostring(var.worker_memory)
  execution_role_arn       = aws_iam_role.ecs_execution.arn
  task_role_arn            = aws_iam_role.worker_task.arn

  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }

  volume {
    name = "tmp"
  }

  container_definitions = jsonencode([
    {
      name                   = "worker"
      image                  = "${data.terraform_remote_state.shared.outputs.ecr_worker_repository_url}:${var.image_tag}"
      essential              = true
      readonlyRootFilesystem = true
      stopTimeout            = 60

      mountPoints = [
        {
          sourceVolume  = "tmp"
          containerPath = "/tmp"
          readOnly      = false
        }
      ]

      linuxParameters = {
        initProcessEnabled = true
        capabilities = {
          drop = ["ALL"]
        }
      }

      environment = [
        { name = "AWS_REGION", value = var.aws_region },
        { name = "DOCGUARD_S3_BUCKET", value = data.terraform_remote_state.shared.outputs.s3_bucket_name },
        { name = "DOCGUARD_SQS_QUEUE_URL", value = data.terraform_remote_state.shared.outputs.sqs_queue_url },
        { name = "DOCGUARD_DDB_TABLE", value = data.terraform_remote_state.shared.outputs.ddb_table_name },
        { name = "BEDROCK_MODE", value = var.bedrock_mode },
        { name = "BEDROCK_MODEL_ID", value = var.bedrock_model_id },
        { name = "BEDROCK_MAX_TOKENS", value = tostring(var.bedrock_max_tokens) },
        { name = "DOCGUARD_ROUTE", value = var.docguard_route },
        { name = "STUB_LATENCY_MS", value = tostring(var.stub_latency_ms) },
        { name = "SQS_WAIT_SECONDS", value = "10" },
      ]

      logConfiguration = {
        logDriver = "awslogs"
        options = {
          "awslogs-group"         = aws_cloudwatch_log_group.worker.name
          "awslogs-region"        = var.aws_region
          "awslogs-stream-prefix" = "ecs"
        }
      }
    }
  ])
}

resource "aws_ecs_service" "worker" {
  name                   = "${var.project_prefix}-${var.environment}-worker"
  cluster                = aws_ecs_cluster.main.id
  task_definition        = aws_ecs_task_definition.worker.arn
  desired_count          = var.worker_desired_count
  platform_version       = "1.4.0"
  enable_execute_command = false

  capacity_provider_strategy {
    capacity_provider = "FARGATE_SPOT"
    weight            = 1
  }

  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }

  network_configuration {
    subnets          = data.terraform_remote_state.shared.outputs.private_subnet_ids
    security_groups  = [aws_security_group.worker.id]
    assign_public_ip = false
  }

  lifecycle {
    ignore_changes = [desired_count]
  }

  depends_on = [
    aws_route.private_nat,
    aws_iam_role_policy.ecs_execution,
    aws_iam_role_policy.worker_task,
  ]
}
