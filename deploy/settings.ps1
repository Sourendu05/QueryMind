# Sends the server's settings to AWS, encrypted. Run it on your own computer:
#   powershell -ExecutionPolicy Bypass -File deploy\settings.ps1
# The first time it makes .env.aws from .env, with new passwords and access keys for the
# server. After that it only sends .env.aws again, so you can edit that file.
$ErrorActionPreference = "Stop"
Set-Location (Split-Path $PSScriptRoot)
if (-not $env:AWS_PROFILE) { $env:AWS_PROFILE = "querymind" }
if (-not $env:AWS_REGION) { $env:AWS_REGION = "ap-northeast-1" }

$new = "ADMIN_PASSWORD", "MONITOR_PASSWORD", "CHANGE_PASSWORD", "AGENT_PASSWORD",
       "REPLICATION_PASSWORD", "GRAFANA_PASSWORD", "VIEWER_API_KEY", "APPROVER_API_KEY"
# APP_PASSWORD stays the same: the warehouse database already knows it.
$fixed = @{ UI_BIND = "0.0.0.0:80"; WATCHER = "off"; COMPOSE_PROFILES = "standby,monitoring" }

if (-not (Test-Path .env.aws)) {
    $random = [Security.Cryptography.RandomNumberGenerator]::Create()
    $lines = @(Get-Content .env | Where-Object { $_ -match "^([A-Z0-9_]+)=" -and
        $Matches[1] -notin $new -and -not $fixed.ContainsKey($Matches[1]) })
    foreach ($name in $new) {
        $bytes = New-Object byte[] 24
        $random.GetBytes($bytes)
        $lines += "$name=" + -join ($bytes | ForEach-Object { $_.ToString("x2") })
    }
    foreach ($name in $fixed.Keys) { $lines += "$name=$($fixed[$name])" }
    [IO.File]::WriteAllText("$PWD\.env.aws", ($lines -join "`n") + "`n")
    Write-Host "Made .env.aws with new passwords. It stays on this computer and off GitHub."
}
if (Select-String -Path .env.aws -Pattern "^LLM_BASE_URL=.*(localhost|127\.0\.0\.1|host\.docker\.internal|//10\.|//192\.168\.)" -Quiet) {
    Write-Warning "LLM_BASE_URL points to this computer or network. The server can't reach it: change it in .env.aws."
}
aws ssm put-parameter --name /querymind/env --type SecureString --tier Intelligent-Tiering `
    --value file://.env.aws --overwrite --query Version --output text | Out-Null
if ($LASTEXITCODE -ne 0) { throw "AWS did not store the settings; the line above says why." }
Write-Host "Done: the settings are stored in AWS. Your sign-in keys for the server are in .env.aws."
