<#
.SYNOPSIS
    Bootstraps Project 17 (n8n Employee IT Offboarding) on Windows 10/11 or Linux PowerShell 7.
#>
[CmdletBinding()]
param(
    [ValidateSet("standalone", "attach")]
    [string]$Mode = "standalone"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

function Get-RandomHex {
    param([int]$ByteCount)
    $bytes = New-Object byte[] $ByteCount
    [System.Security.Cryptography.RandomNumberGenerator]::Fill($bytes)
    return ([System.BitConverter]::ToString($bytes) -replace "-", "").ToLowerInvariant()
}

$projectRoot = Split-Path -Parent $PSScriptRoot
Push-Location $projectRoot
try {
    Write-Output "[bootstrap.ps1] Project 17: n8n Employee IT Offboarding (Mode=$Mode)"

    $envPath = Join-Path $projectRoot ".env"
    if (-not (Test-Path $envPath)) {
        Write-Output "[bootstrap.ps1] Generating .env with cryptographically random secrets..."
        $envLines = @(
            "PROJECT_VERSION=1.0.0",
            "TZ=Asia/Manila",
            "CONNECTOR_MODE=mock",
            "DEFAULT_IDP_PROVIDER=google_workspace",
            "GOOGLE_WORKSPACE_DOMAIN=company.local",
            "ENTRA_TENANT_ID=",
            "ENTRA_CLIENT_ID=",
            "ENTRA_CLIENT_SECRET=",
            "SLACK_SCIM_TOKEN=",
            "GITHUB_ORG=company-eng",
            "GITHUB_TOKEN=",
            "JIRA_BASE_URL=",
            "JIRA_API_EMAIL=",
            "JIRA_API_TOKEN=",
            "MDM_API_URL=",
            "MDM_API_TOKEN=",
            "META_PG_DB=offboard_meta",
            "META_PG_USER=offboard_admin",
            "META_PG_PASSWORD=$(Get-RandomHex 20)",
            "HUB_HOST_PORT=8107",
            "OFFBOARD_API_TOKEN=$(Get-RandomHex 24)",
            "OFFBOARD_HMAC_SECRET=$(Get-RandomHex 32)",
            "SLA_REVOCATION_MINUTES=15",
            "GRAFANA_HOST_PORT=3009",
            "GRAFANA_ADMIN_USER=admin",
            "GRAFANA_ADMIN_PASSWORD=$(Get-RandomHex 16)",
            "N8N_HOST_PORT=5687",
            "N8N_ENCRYPTION_KEY=$(Get-RandomHex 24)",
            "N8N_OWNER_EMAIL=admin@offboard.local",
            "N8N_OWNER_PASSWORD=Off!$(Get-RandomHex 10)",
            "N8N_WEBHOOK_BASE=http://127.0.0.1:5687",
            "N8N_CONTAINER=offboard-n8n"
        )
        [System.IO.File]::WriteAllLines($envPath, $envLines, [System.Text.UTF8Encoding]::new($false))
    }

    $envMap = @{}
    foreach ($line in (Get-Content -Path $envPath)) {
        if ($line -match '^\s*#' -or $line -notmatch '=') { continue }
        $parts = $line.Split('=', 2)
        $envMap[$parts[0].Trim()] = $parts[1].Trim()
    }

    if ($Mode -eq "standalone") {
        & docker compose --profile standalone up -d --build
    } else {
        & docker compose up -d --build
        & docker network connect offboard_net n8n 2>$null
    }

    $hubPort = $envMap["HUB_HOST_PORT"]
    $grafPort = $envMap["GRAFANA_HOST_PORT"]
    $n8nPort = $envMap["N8N_HOST_PORT"]
    $n8nContainer = $envMap["N8N_CONTAINER"]

    Write-Output "[bootstrap.ps1] Waiting for it-offboarding-hub and Grafana..."
    for ($i = 0; $i -lt 45; $i++) {
        try {
            $h = Invoke-RestMethod -Uri "http://127.0.0.1:$hubPort/health" -TimeoutSec 3
            $g = Invoke-RestMethod -Uri "http://127.0.0.1:$grafPort/api/health" -TimeoutSec 3
            if ($h.status -eq "ok" -and $g.database -eq "ok") { break }
        } catch {
            Start-Sleep -Seconds 2
        }
    }

    if ($Mode -eq "standalone") {
        Write-Output "[bootstrap.ps1] Waiting for standalone n8n on 127.0.0.1:$n8nPort..."
        for ($i = 0; $i -lt 45; $i++) {
            try {
                $nz = Invoke-RestMethod -Uri "http://127.0.0.1:$n8nPort/healthz/readiness" -TimeoutSec 3
                if ($nz.status -eq "ok") { break }
            } catch {
                Start-Sleep -Seconds 2
            }
        }

        $ownerBody = @{
            email     = $envMap["N8N_OWNER_EMAIL"]
            firstName = "Jhaycee"
            lastName  = "Acain"
            password  = $envMap["N8N_OWNER_PASSWORD"]
        } | ConvertTo-Json
        try {
            Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:$n8nPort/rest/owner/setup" -ContentType "application/json" -Body $ownerBody -TimeoutSec 10 | Out-Null
        } catch {
            Write-Output "[bootstrap.ps1] Owner already initialized or skipped."
        }

        $wfs = @(
            "/workflows/01-employee-it-offboarding.json",
            "/workflows/02-selective-retry-compliance.json",
            "/workflows/03-sla-watchdog-alerts.json"
        )
        foreach ($wf in $wfs) {
            & docker exec $n8nContainer n8n import:workflow --input=$wf | Out-Null
        }
        foreach ($wid in @("offboard-wf-01", "offboard-wf-02", "offboard-wf-03")) {
            & docker exec $n8nContainer n8n publish:workflow --id=$wid 2>$null | Out-Null
        }
        & docker restart $n8nContainer | Out-Null
    }

    Write-Output "[bootstrap.ps1] Stack ready!"
    Write-Output "  Control UI : http://127.0.0.1:$hubPort/"
    Write-Output "  Grafana    : http://127.0.0.1:$grafPort/d/offboard-overview"
    if ($Mode -eq "standalone") {
        Write-Output "  n8n        : http://127.0.0.1:$n8nPort/"
    }
} finally {
    Pop-Location
}
