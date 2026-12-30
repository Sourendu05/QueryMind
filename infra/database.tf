# The database the agent works on remotely: one small PostgreSQL on Amazon RDS. It costs
# money while it exists. Only the server above and one person's own address may connect.

# The address of the laptop that runs QueryMind, without /32. It changes with the network.
variable "my_ip" {
  type    = string
  default = ""
}

data "aws_subnets" "all" {
  filter {
    name   = "vpc-id"
    values = [var.vpc_id]
  }
}

resource "aws_db_subnet_group" "warehouse" {
  name       = "${var.name}-db"
  subnet_ids = data.aws_subnets.all.ids
}

resource "aws_security_group" "database" {
  name   = "${var.name}-db"
  vpc_id = var.vpc_id
  ingress {
    from_port       = 5432
    to_port         = 5432
    protocol        = "tcp"
    security_groups = [aws_security_group.app.id]
    cidr_blocks     = var.my_ip == "" ? [] : ["${var.my_ip}/32"]
  }
}

resource "aws_db_parameter_group" "warehouse" {
  name   = "${var.name}-pg17"
  family = "postgres17"
  parameter {
    name         = "shared_preload_libraries"
    value        = "pg_stat_statements"
    apply_method = "pending-reboot"
  }
  parameter {
    name         = "track_io_timing"
    value        = "1"
    apply_method = "pending-reboot" # as AWS records it; the server started with it
  }
}

resource "aws_db_instance" "warehouse" {
  identifier        = "${var.name}-warehouse"
  engine            = "postgres"
  engine_version    = "17"
  instance_class    = "db.t4g.micro"
  allocated_storage = 20
  storage_type      = "gp3"
  storage_encrypted = true
  db_name           = "warehouse"
  username          = "qmadmin"
  # AWS makes the password and keeps it in Secrets Manager. It is never in Terraform.
  manage_master_user_password = true
  db_subnet_group_name        = aws_db_subnet_group.warehouse.name
  vpc_security_group_ids      = [aws_security_group.database.id]
  parameter_group_name        = aws_db_parameter_group.warehouse.name
  # Reachable from the laptop; the firewall above decides who gets in.
  publicly_accessible     = true
  backup_retention_period = 1
  skip_final_snapshot     = true # made-up data only
}

output "database_host" { value = aws_db_instance.warehouse.address }
output "database_secret" { value = aws_db_instance.warehouse.master_user_secret[0].secret_arn }
