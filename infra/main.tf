# One small server for QueryMind, reached only through CloudFront (which gives HTTPS).
# The network (VPC and public subnet) already exists; terraform.tfvars names it.

terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
  # Terraform's memory file. Create this bucket once, before `terraform init`.
  backend "s3" {
    bucket       = "querymind-tfstate-sourendu05"
    key          = "querymind/terraform.tfstate"
    region       = "ap-northeast-1"
    use_lockfile = true
  }
}

variable "region" { default = "ap-northeast-1" }
variable "vpc_id" { type = string }
variable "subnet_id" { type = string }
# Set this if you may not create IAM roles and IT gave you an instance profile.
variable "existing_instance_profile" { default = "" }
# Names the role, firewall and settings path. Change it if a colleague deploys this
# project in the same account.
variable "name" { default = "querymind" }
# Who may open Grafana on port 3000. It is plain HTTP; ["0.0.0.0/0"] means the whole internet.
variable "grafana_from" {
  type    = list(string)
  default = []
}

provider "aws" {
  region = var.region
  default_tags { tags = { Project = "QueryMind" } }
}

data "aws_ssm_parameter" "ubuntu" {
  name = "/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"
}
data "aws_ec2_managed_prefix_list" "cloudfront" {
  name = "com.amazonaws.global.cloudfront.origin-facing"
}
data "aws_cloudfront_cache_policy" "off" { name = "Managed-CachingDisabled" }
data "aws_cloudfront_origin_request_policy" "all" { name = "Managed-AllViewer" }

# Only CloudFront may reach port 80, only your own address (my_ip) may use SSH, and only
# grafana_from may open Grafana.
resource "aws_security_group" "app" {
  name   = var.name
  vpc_id = var.vpc_id
  ingress {
    from_port       = 80
    to_port         = 80
    protocol        = "tcp"
    prefix_list_ids = [data.aws_ec2_managed_prefix_list.cloudfront.id]
  }
  dynamic "ingress" {
    for_each = var.my_ip == "" ? [] : [1]
    content {
      from_port   = 2222 # not 22: some networks send port 22 out through a shared address
      to_port     = 2222
      protocol    = "tcp"
      cidr_blocks = ["${var.my_ip}/32"]
    }
  }
  dynamic "ingress" {
    for_each = length(var.grafana_from) == 0 ? [] : [1]
    content {
      from_port   = 3000
      to_port     = 3000
      protocol    = "tcp"
      cidr_blocks = var.grafana_from
    }
  }
  egress {
    from_port   = 0
    to_port     = 0
    protocol    = "-1"
    cidr_blocks = ["0.0.0.0/0"]
  }
}

# The server may be managed by Session Manager and may read only /querymind/* settings.
resource "aws_iam_role" "app" {
  count = var.existing_instance_profile == "" ? 1 : 0
  name  = "${var.name}-ec2"
  assume_role_policy = jsonencode({
    Version = "2012-10-17"
    Statement = [{ Effect = "Allow", Action = "sts:AssumeRole",
    Principal = { Service = "ec2.amazonaws.com" } }]
  })
}
resource "aws_iam_role_policy_attachment" "ssm" {
  count      = length(aws_iam_role.app)
  role       = aws_iam_role.app[0].name
  policy_arn = "arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore"
}
resource "aws_iam_role_policy" "settings" {
  count = length(aws_iam_role.app)
  name  = "read-${var.name}-settings"
  role  = aws_iam_role.app[0].id
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = [
      { Effect = "Allow", Action = "ssm:GetParameter",
      Resource = "arn:aws:ssm:${var.region}:*:parameter/${var.name}/*" },
      # The Session Manager policy above allows reading every parameter; take that back.
      { Effect = "Deny", Action = ["ssm:GetParameter", "ssm:GetParameters"],
      NotResource = "arn:aws:ssm:${var.region}:*:parameter/${var.name}/*" },
    ]
  })
}
resource "aws_iam_instance_profile" "app" {
  count = length(aws_iam_role.app)
  name  = "${var.name}-ec2"
  role  = aws_iam_role.app[0].name
}

resource "aws_instance" "app" {
  ami                         = data.aws_ssm_parameter.ubuntu.value
  instance_type               = "t3.medium"
  subnet_id                   = var.subnet_id
  associate_public_ip_address = true
  vpc_security_group_ids      = [aws_security_group.app.id]
  iam_instance_profile        = var.existing_instance_profile != "" ? var.existing_instance_profile : aws_iam_instance_profile.app[0].name
  # One network hop: the server can ask for its AWS keys, a container on it cannot.
  metadata_options {
    http_tokens                 = "required"
    http_put_response_hop_limit = 1
  }
  root_block_device {
    volume_size = 30
    volume_type = "gp3"
    encrypted   = true
  }
  user_data = <<-EOF
    #!/bin/bash
    apt-get update
    apt-get install -y docker.io docker-compose-v2 docker-buildx git
    snap install aws-cli --classic
  EOF
  lifecycle { ignore_changes = [ami] } # a newer Ubuntu image must not replace the server
  tags = { Name = var.name }
}

# A fixed address that stays the same after stop and start.
resource "aws_eip" "app" {
  instance = aws_instance.app.id
  domain   = "vpc"
}

resource "aws_cloudfront_distribution" "app" {
  enabled     = true
  price_class = "PriceClass_200"
  origin {
    origin_id   = "ec2"
    domain_name = aws_eip.app.public_dns
    custom_origin_config {
      # shortcut: CloudFront reaches the server over plain HTTP; use HTTPS with a domain
      # name and certificate before any real data.
      http_port              = 80
      https_port             = 443
      origin_protocol_policy = "http-only"
      origin_ssl_protocols   = ["TLSv1.2"]
    }
  }
  default_cache_behavior {
    target_origin_id         = "ec2"
    viewer_protocol_policy   = "redirect-to-https"
    allowed_methods          = ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"]
    cached_methods           = ["GET", "HEAD"]
    cache_policy_id          = data.aws_cloudfront_cache_policy.off.id
    origin_request_policy_id = data.aws_cloudfront_origin_request_policy.all.id
  }
  restrictions {
    geo_restriction { restriction_type = "none" }
  }
  viewer_certificate { cloudfront_default_certificate = true }
}

output "url" { value = "https://${aws_cloudfront_distribution.app.domain_name}" }
output "instance_id" { value = aws_instance.app.id }
