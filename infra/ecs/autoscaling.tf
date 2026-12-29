resource "aws_appautoscaling_target" "worker" {
  max_capacity       = var.worker_max_capacity
  min_capacity       = var.worker_min_capacity
  resource_id        = "service/${aws_ecs_cluster.main.name}/${aws_ecs_service.worker.name}"
  scalable_dimension = "ecs:service:DesiredCount"
  service_namespace  = "ecs"
}

# Step Scaling enables true 0 -> N scale-out from SQS backlog (Target Tracking cannot scale from 0).
resource "aws_appautoscaling_policy" "worker_scale_out" {
  name               = "${var.project_prefix}-${var.environment}-worker-sqs-scale-out"
  policy_type        = "StepScaling"
  resource_id        = aws_appautoscaling_target.worker.resource_id
  scalable_dimension = aws_appautoscaling_target.worker.scalable_dimension
  service_namespace  = aws_appautoscaling_target.worker.service_namespace

  step_scaling_policy_configuration {
    adjustment_type         = "ChangeInCapacity"
    cooldown                = 60
    metric_aggregation_type = "Maximum"

    # Alarm threshold = 1 visible message.
    # [0, 10) above threshold => 1..10 visible messages => add +2 Spot workers.
    step_adjustment {
      metric_interval_lower_bound = "0"
      metric_interval_upper_bound = "10"
      scaling_adjustment          = 2
    }

    # [10, inf) above threshold => >= 11 visible messages => add +4 Spot workers (capped at max_capacity).
    step_adjustment {
      metric_interval_lower_bound = "10"
      scaling_adjustment          = 4
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "sqs_backlog_high" {
  alarm_name          = "${var.project_prefix}-${var.environment}-ecs-sqs-backlog-high"
  alarm_description   = "Scale out ECS Fargate Spot workers when SQS has visible invoice jobs"
  namespace           = "AWS/SQS"
  metric_name         = "ApproximateNumberOfMessagesVisible"
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  dimensions = {
    QueueName = data.terraform_remote_state.shared.outputs.sqs_queue_name
  }

  alarm_actions = [aws_appautoscaling_policy.worker_scale_out.arn]
}

# Scale back to 0 ONLY when BOTH visible AND in-flight (NotVisible) messages are 0 for 3 minutes.
resource "aws_appautoscaling_policy" "worker_scale_in" {
  name               = "${var.project_prefix}-${var.environment}-worker-sqs-scale-to-zero"
  policy_type        = "StepScaling"
  resource_id        = aws_appautoscaling_target.worker.resource_id
  scalable_dimension = aws_appautoscaling_target.worker.scalable_dimension
  service_namespace  = aws_appautoscaling_target.worker.service_namespace

  step_scaling_policy_configuration {
    adjustment_type         = "ExactCapacity"
    cooldown                = 120
    metric_aggregation_type = "Maximum"

    step_adjustment {
      metric_interval_upper_bound = "0"
      scaling_adjustment          = 0
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "sqs_backlog_empty" {
  alarm_name          = "${var.project_prefix}-${var.environment}-ecs-sqs-backlog-empty"
  alarm_description   = "Scale ECS Fargate Spot workers to zero when SQS visible plus in-flight jobs stay zero"
  evaluation_periods  = 3
  threshold           = 0
  comparison_operator = "LessThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  metric_query {
    id          = "e1"
    expression  = "m1 + m2"
    label       = "TotalVisibleAndInFlightMessages"
    return_data = true
  }

  metric_query {
    id = "m1"
    metric {
      metric_name = "ApproximateNumberOfMessagesVisible"
      namespace   = "AWS/SQS"
      period      = 60
      stat        = "Maximum"
      dimensions = {
        QueueName = data.terraform_remote_state.shared.outputs.sqs_queue_name
      }
    }
  }

  metric_query {
    id = "m2"
    metric {
      metric_name = "ApproximateNumberOfMessagesNotVisible"
      namespace   = "AWS/SQS"
      period      = 60
      stat        = "Maximum"
      dimensions = {
        QueueName = data.terraform_remote_state.shared.outputs.sqs_queue_name
      }
    }
  }

  alarm_actions = [aws_appautoscaling_policy.worker_scale_in.arn]
}
