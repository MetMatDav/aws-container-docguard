resource "aws_lb" "api" {
  name                       = "${var.project_prefix}-${var.environment}-ecs-alb"
  internal                   = false
  load_balancer_type         = "application"
  security_groups            = [aws_security_group.alb.id]
  subnets                    = data.terraform_remote_state.shared.outputs.public_subnet_ids
  drop_invalid_header_fields = true

  tags = {
    Name = "${var.project_prefix}-${var.environment}-ecs-alb"
  }
}

resource "aws_lb_target_group" "api" {
  name                 = "${var.project_prefix}-${var.environment}-ecs-api-tg"
  port                 = 8000
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = data.terraform_remote_state.shared.outputs.vpc_id
  deregistration_delay = 30

  health_check {
    enabled             = true
    path                = "/healthz"
    protocol            = "HTTP"
    matcher             = "200"
    interval            = 15
    timeout             = 5
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }

  tags = {
    Name = "${var.project_prefix}-${var.environment}-ecs-api-tg"
  }
}

resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.api.arn
  port              = 80
  protocol          = "HTTP"

  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.api.arn
  }
}
