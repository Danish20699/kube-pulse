output "vpc_id" {
  value = aws_vpc.main.id
}

output "instance_id" {
  value = aws_instance.app.id
}

output "public_ip" {
  value = aws_instance.app.public_ip
}

output "dashboard_url" {
  value = "http://${aws_instance.app.public_ip}/dashboard"
}

output "health_url" {
  value = "http://${aws_instance.app.public_ip}/healthz"
}

output "ssm_command" {
  value = "aws ssm start-session --target ${aws_instance.app.id} --region ${var.aws_region}"
}
