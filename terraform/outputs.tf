output "api_endpoint" {
  description = "Base URL for the comment scoring API."
  value       = aws_apigatewayv2_stage.prod.invoke_url
}

output "comment_decisions_queue_url" {
  description = "URL of the SQS queue that receives comment decision events."
  value       = aws_sqs_queue.comment_decisions.id
}

output "comment_errors_queue_url" {
  description = "URL of the SQS queue that receives error events."
  value       = aws_sqs_queue.comment_errors.id
}


