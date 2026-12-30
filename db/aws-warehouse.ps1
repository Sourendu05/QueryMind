# The warehouse database on Amazon RDS, made by infra/database.tf.
#   .\db\aws-warehouse.ps1          first time: settings in .env, tables, logins, restart
#   .\db\aws-warehouse.ps1 slow     also stale, dead, traffic, clean: plant a problem
# The administrator's password is read from AWS Secrets Manager each time, kept only in this
# process, and never shown or written to a file.
param([string]$Action = "setup")
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
if (-not $env:AWS_PROFILE) { $env:AWS_PROFILE = "querymind" }
if (-not $env:AWS_REGION) { $env:AWS_REGION = "ap-northeast-1" }

function Get-Output($name) {
    $value = terraform -chdir=infra output -raw $name
    if ($LASTEXITCODE -ne 0) { throw "Terraform has no output '$name'. Is the database created?" }
    $value
}
function New-Password {
    $bytes = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    -join ($bytes | ForEach-Object { $_.ToString("x2") })
}
# Adds a setting to .env. A value that is already there stays, unless -Replace is given.
function Set-Setting($name, $value, [switch]$Replace) {
    $text = [IO.File]::ReadAllText("$PWD\.env")
    $line = "(?m)^$name=(.*?)\r?$"
    if ($text -match $line) {
        if (-not $Replace -and $Matches[1]) { return }
        $text = [regex]::Replace($text, $line, "$name=$value")
    } else {
        $text = $text.TrimEnd() + "`n$name=$value`n"
    }
    [IO.File]::WriteAllText("$PWD\.env", $text)
}

if ($Action -eq "setup") {
    Set-Setting DB_WAREHOUSE_HOST (Get-Output database_host) -Replace
    Set-Setting DB_WAREHOUSE_DATABASE warehouse
    foreach ($name in "PASSWORD", "READER_PASSWORD", "CHANGE_PASSWORD") {
        Set-Setting "DB_WAREHOUSE_$name" (New-Password)
    }
    $current = ([regex]::Match([IO.File]::ReadAllText("$PWD\.env"), "(?m)^OTHER_DATABASES=(.*?)\r?$")).Groups[1].Value
    if (-not $current) { $current = "standby" }
    $names = @($current -split "," | ForEach-Object { $_.Trim() } |
        Where-Object { $_ -and $_ -ne "inventory" -and $_ -ne "warehouse" }) + "warehouse"
    Set-Setting OTHER_DATABASES ($names -join ",") -Replace
}

try {
    $secret = aws secretsmanager get-secret-value --secret-id (Get-Output database_secret) `
        --query SecretString --output text | ConvertFrom-Json
    if (-not $secret) { throw "The administrator's password could not be read from AWS." }
    $env:PGUSER = $secret.username
    $env:PGPASSWORD = $secret.password
    docker compose run --rm --build -e PGUSER -e PGPASSWORD warehouse $Action @args
    if ($LASTEXITCODE -ne 0) { throw "The step did not finish; the lines above say why." }
} finally {
    Remove-Item Env:PGUSER, Env:PGPASSWORD -ErrorAction SilentlyContinue
}
if ($Action -eq "setup") {
    docker compose up -d --build api ui
    Write-Host 'Done. Open the Databases page and press "Check again".'
}
