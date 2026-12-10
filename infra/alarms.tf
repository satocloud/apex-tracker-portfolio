locals {
  monitoring_tags = {
    Project     = "APEX-TRACKER"
    Environment = "example"
    ManagedBy   = "Terraform"
  }

  collector_dimensions = { FunctionName = aws_lambda_function.collector.function_name }
  web_dimensions       = { FunctionName = aws_lambda_function.web.function_name }
  dynamodb_dimensions  = { TableName = aws_dynamodb_table.history.name }
  scheduler_dimensions = { ScheduleGroup = aws_scheduler_schedule.collector.group_name }

  monitoring_alarms = {
    portfolio-demo-collector-errors = {
      description = "収集用Lambdaの実行エラーを1件以上検知。"
      namespace   = "AWS/Lambda"
      metric_name = "Errors"
      dimensions  = local.collector_dimensions
    }
    portfolio-demo-collector-duration = {
      description = "収集用Lambdaの処理時間が45秒以上。タイムアウトは60秒。"
      namespace   = "AWS/Lambda"
      metric_name = "Duration"
      dimensions  = local.collector_dimensions
      statistic   = "Maximum"
      unit        = "Milliseconds"
      threshold   = 45000
    }
    portfolio-demo-web-errors = {
      description = "Web用Lambdaの実行エラーを1件以上検知。"
      namespace   = "AWS/Lambda"
      metric_name = "Errors"
      dimensions  = local.web_dimensions
    }
    portfolio-demo-web-duration = {
      description = "Web用Lambdaの処理時間が10秒以上。画面のリクエストタイムアウトは12秒。"
      namespace   = "AWS/Lambda"
      metric_name = "Duration"
      dimensions  = local.web_dimensions
      statistic   = "Maximum"
      unit        = "Milliseconds"
      threshold   = 10000
    }
    portfolio-demo-web-url-5xx = {
      description = "Web用Function URLが返すHTTP 5xxを1件以上検知。"
      namespace   = "AWS/Lambda"
      metric_name = "Url5xxCount"
      dimensions  = { FunctionName = aws_lambda_function_url.web.function_name }
    }
    portfolio-demo-dynamodb-read-throttling = {
      description        = "DynamoDBの読取スロットリングが直近3期間のうち2期間で発生。"
      namespace          = "AWS/DynamoDB"
      metric_name        = "ReadThrottleEvents"
      dimensions         = local.dynamodb_dimensions
      evaluation_periods = 3
      datapoints         = 2
    }
    portfolio-demo-dynamodb-write-throttling = {
      description        = "DynamoDBの書込スロットリングが直近3期間のうち2期間で発生。"
      namespace          = "AWS/DynamoDB"
      metric_name        = "WriteThrottleEvents"
      dimensions         = local.dynamodb_dimensions
      evaluation_periods = 3
      datapoints         = 2
    }
    portfolio-demo-scheduler-target-errors = {
      description = "Collectorを含むスケジュールグループのターゲット配信エラーを検知。"
      namespace   = "AWS/Scheduler"
      metric_name = "TargetErrorCount"
      dimensions  = local.scheduler_dimensions
    }
    portfolio-demo-scheduler-invocations-dropped = {
      description = "Collectorを含むスケジュールグループで再試行を終えた未配信イベントを検知。"
      namespace   = "AWS/Scheduler"
      metric_name = "InvocationDroppedCount"
      dimensions  = local.scheduler_dimensions
    }
  }
}

resource "aws_cloudwatch_metric_alarm" "monitoring" {
  for_each = local.monitoring_alarms

  alarm_name        = each.key
  alarm_description = each.value.description
  namespace         = each.value.namespace
  metric_name       = each.value.metric_name
  dimensions        = each.value.dimensions
  statistic         = try(each.value.statistic, "Sum")
  unit              = try(each.value.unit, "Count")
  threshold         = try(each.value.threshold, 1)

  period              = 60
  evaluation_periods  = try(each.value.evaluation_periods, 1)
  datapoints_to_alarm = try(each.value.datapoints, 1)
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"

  alarm_actions = [aws_sns_topic.alerts.arn]
  tags          = local.monitoring_tags

  depends_on = [aws_sns_topic_policy.alerts]
}
