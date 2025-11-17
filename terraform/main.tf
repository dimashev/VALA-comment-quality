locals {
  resource_prefix = "${var.project_name}-${var.environment}"
}

data "aws_caller_identity" "current" {}

data "aws_region" "current" {}

# Package Lambda source code from ../lambda_src directory into a ZIP file.
data "archive_file" "comment_service_zip" {
  type        = "zip"
  source_dir  = "${path.module}/../lambda_src"
  output_path = "${path.module}/../build/comment_service.zip"
}

# SQS queues
resource "aws_sqs_queue" "comment_decisions" {
  name                       = "${local.resource_prefix}-comment-decisions"
  visibility_timeout_seconds = var.lambda_timeout_seconds * 2
}

resource "aws_sqs_queue" "comment_errors" {
  name                       = "${local.resource_prefix}-comment-errors"
  visibility_timeout_seconds = 60
}

# SSM parameters for configuration
resource "aws_ssm_parameter" "heuristic_grey_zone_low" {
  name        = "/${var.project_name}/${var.environment}/heuristic/grey_zone_low"
  description = "Lower bound for heuristic grey zone."
  type        = "String"
  value       = "0.4"
}

resource "aws_ssm_parameter" "heuristic_grey_zone_high" {
  name        = "/${var.project_name}/${var.environment}/heuristic/grey_zone_high"
  description = "Upper bound for heuristic grey zone."
  type        = "String"
  value       = "0.7"
}

resource "aws_ssm_parameter" "llm_enabled" {
  name        = "/${var.project_name}/${var.environment}/llm/enabled"
  description = "Kill switch for LLM usage."
  type        = "String"
  value       = "true"
}

resource "aws_ssm_parameter" "llm_provider" {
  name        = "/${var.project_name}/${var.environment}/llm/provider"
  description = "Current LLM provider identifier (e.g., openai)."
  type        = "String"
  value       = "openai"
}

resource "aws_ssm_parameter" "llm_timeout_ms" {
  name        = "/${var.project_name}/${var.environment}/llm/timeout_ms"
  description = "Timeout in milliseconds for LLM calls."
  type        = "String"
  value       = "200"
}

resource "aws_ssm_parameter" "llm_max_retries" {
  name        = "/${var.project_name}/${var.environment}/llm/max_retries"
  description = "Maximum number of retries for LLM calls."
  type        = "String"
  value       = "2"
}

# IAM role and policy for Lambda
data "aws_iam_policy_document" "lambda_assume_role" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["lambda.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "lambda_exec" {
  name               = "${local.resource_prefix}-lambda-exec"
  assume_role_policy = data.aws_iam_policy_document.lambda_assume_role.json
}

data "aws_iam_policy_document" "lambda_policy" {
  statement {
    sid    = "AllowCloudWatchLogs"
    effect = "Allow"

    actions = [
      "logs:CreateLogGroup",
      "logs:CreateLogStream",
      "logs:PutLogEvents",
    ]

    resources = ["arn:aws:logs:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:*"]
  }

  statement {
    sid    = "AllowSSMRead"
    effect = "Allow"

    actions = [
      "ssm:GetParameter",
      "ssm:GetParameters",
      "ssm:GetParametersByPath",
    ]

    resources = [
      "arn:aws:ssm:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:parameter/${var.project_name}/${var.environment}/*",
      "arn:aws:ssm:${data.aws_region.current.name}:${data.aws_caller_identity.current.account_id}:parameter${var.openai_api_key_ssm_param_name}",
    ]
  }

  statement {
    sid    = "AllowSQSSend"
    effect = "Allow"

    actions = [
      "sqs:SendMessage",
    ]

    resources = [
      aws_sqs_queue.comment_decisions.arn,
      aws_sqs_queue.comment_errors.arn,
    ]
  }

  statement {
    sid    = "AllowCloudWatchMetrics"
    effect = "Allow"

    actions = [
      "cloudwatch:PutMetricData",
    ]

    resources = ["*"]
  }
}

resource "aws_iam_policy" "lambda_policy" {
  name   = "${local.resource_prefix}-lambda-policy"
  policy = data.aws_iam_policy_document.lambda_policy.json
}

resource "aws_iam_role_policy_attachment" "lambda_policy_attach" {
  role       = aws_iam_role.lambda_exec.name
  policy_arn = aws_iam_policy.lambda_policy.arn
}

# Lambda function
resource "aws_lambda_function" "comment_service" {
  function_name = "${local.resource_prefix}-comment-service"
  role          = aws_iam_role.lambda_exec.arn
  handler       = "main.lambda_handler"
  runtime       = "python3.11"

  filename         = data.archive_file.comment_service_zip.output_path
  source_code_hash = data.archive_file.comment_service_zip.output_base64sha256

  memory_size = var.lambda_memory_mb
  timeout     = var.lambda_timeout_seconds

  environment {
    variables = {
      PROJECT_NAME                  = var.project_name
      ENVIRONMENT                   = var.environment
      DECISIONS_QUEUE_URL           = aws_sqs_queue.comment_decisions.id
      ERRORS_QUEUE_URL              = aws_sqs_queue.comment_errors.id
      OPENAI_API_KEY_SSM_PARAM_NAME = var.openai_api_key_ssm_param_name
    }
  }
}

# API Gateway HTTP API (API Gateway v2)
resource "aws_apigatewayv2_api" "comment_api" {
  name          = "${local.resource_prefix}-comment-api"
  protocol_type = "HTTP"
}

resource "aws_apigatewayv2_integration" "lambda_integration" {
  api_id                 = aws_apigatewayv2_api.comment_api.id
  integration_type       = "AWS_PROXY"
  integration_method     = "POST"
  integration_uri        = aws_lambda_function.comment_service.arn
  payload_format_version = "2.0"
}

resource "aws_apigatewayv2_route" "score_comment" {
  api_id    = aws_apigatewayv2_api.comment_api.id
  route_key = "POST /score_comment"

  target = "integrations/${aws_apigatewayv2_integration.lambda_integration.id}"
}

resource "aws_apigatewayv2_stage" "prod" {
  api_id      = aws_apigatewayv2_api.comment_api.id
  name        = "prod"
  auto_deploy = true
}

# Permit API Gateway to invoke the Lambda
resource "aws_lambda_permission" "apigw_invoke" {
  statement_id  = "AllowAPIGatewayInvoke"
  action        = "lambda:InvokeFunction"
  function_name = aws_lambda_function.comment_service.arn
  principal     = "apigateway.amazonaws.com"

  source_arn = "${aws_apigatewayv2_api.comment_api.execution_arn}/*/*"
}

# CloudWatch alarms (example: Lambda errors and latency)
resource "aws_cloudwatch_metric_alarm" "lambda_error_rate_high" {
  alarm_name          = "${local.resource_prefix}-lambda-errors-high"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "Errors"
  namespace           = "AWS/Lambda"
  period              = 60
  statistic           = "Sum"
  threshold           = 5

  dimensions = {
    FunctionName = aws_lambda_function.comment_service.function_name
  }
}

resource "aws_cloudwatch_metric_alarm" "lambda_latency_high" {
  alarm_name          = "${local.resource_prefix}-lambda-latency-high"
  comparison_operator = "GreaterThanThreshold"
  evaluation_periods  = 1
  metric_name         = "Duration"
  namespace           = "AWS/Lambda"
  period              = 60
  statistic           = "p95"
  threshold           = 250

  dimensions = {
    FunctionName = aws_lambda_function.comment_service.function_name
  }
}


