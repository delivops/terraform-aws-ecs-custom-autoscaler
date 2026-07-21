output "lambda_function_arn" {
  description = "ARN of the autoscaler Lambda function"
  value       = module.lambda_function.lambda_function_arn
}

output "lambda_function_name" {
  description = "Name of the autoscaler Lambda function"
  value       = module.lambda_function.lambda_function_name
}

output "log_group_name" {
  description = "CloudWatch log group name for the autoscaler"
  value       = aws_cloudwatch_log_group.lambda.name
}

output "schedule_rule_arn" {
  description = "ARN of the EventBridge schedule rule"
  value       = aws_cloudwatch_event_rule.schedule.arn
}

output "dead_letter_queue_arn" {
  description = "ARN of the dead-letter queue, if created"
  value       = try(aws_sqs_queue.dlq[0].arn, null)
}

output "error_alarm_arn" {
  description = "ARN of the Lambda error alarm, if created"
  value       = try(aws_cloudwatch_metric_alarm.errors[0].arn, null)
}
