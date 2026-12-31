<#
.SYNOPSIS
    Cross-platform PowerShell 7 live verification suite for Project 17 (n8n Employee IT Offboarding).
#>
[CmdletBinding()]
param(
    [ValidateSet("standalone", "attach")]
    [string]$Mode = "standalone"
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$projectRoot = Split-Path -Parent $PSScriptRoot
$envPath = Join-Path $projectRoot ".env"
if (-not (Test-Path $envPath)) {
    throw ".env not found at $envPath. Run scripts/bootstrap.ps1 first."
}

$envMap = @{}
foreach ($line in (Get-Content -Path $envPath)) {
    if ($line -match '^\s*#' -or $line -notmatch '=') { continue }
    $parts = $line.Split('=', 2)
    $envMap[$parts[0].Trim()] = $parts[1].Trim()
}

$hubUrl = "http://127.0.0.1:$($envMap['HUB_HOST_PORT'])"
$grafUrl = "http://127.0.0.1:$($envMap['GRAFANA_HOST_PORT'])"
$n8nUrl = if ($Mode -eq "attach") { "https://localhost:8443" } else { $envMap["N8N_WEBHOOK_BASE"] }
$apiToken = $envMap["OFFBOARD_API_TOKEN"]
$headers = @{ "X-Offboard-Token" = $apiToken }

$passed = 0
$failed = 0

function Test-Check {
    param([string]$Title, [bool]$Condition)
    if ($Condition) {
        $script:passed++
        Write-Output ("  [PASS] {0:D2}. {1}" -f $script:passed, $Title)
    } else {
        $script:failed++
        Write-Output ("  [FAIL] {0}" -f $Title)
    }
}

Write-Output "[verify.ps1] Running PowerShell 7 live verification (Mode=$Mode)..."

$health = Invoke-RestMethod -Uri "$hubUrl/health" -TimeoutSec 10
Test-Check "Hub /health returns status=ok" ($health.status -eq "ok")

$graf = Invoke-RestMethod -Uri "$grafUrl/api/health" -TimeoutSec 10
Test-Check "Grafana /api/health returns database=ok" ($graf.database -eq "ok")

$unauthStatus = 0
try {
    Invoke-RestMethod -Uri "$hubUrl/api/v1/offboardings" -TimeoutSec 5 | Out-Null
} catch {
    $unauthStatus = [int]$_.Exception.Response.StatusCode
}
Test-Check "Hub API rejects missing X-Offboard-Token (401)" ($unauthStatus -eq 401)

$empId = "EMP-PS-$([DateTimeOffset]::UtcNow.ToUnixTimeSeconds())"
$body = @{
    employee_id      = $empId
    full_name        = "PowerShell Verify User"
    email            = "$empId@company.local"
    department       = "product"
    profile          = "voluntary_resignation"
    idp_provider     = "entra_id"
    manager_email    = "vp.product@company.local"
    termination_date = "2026-12-22"
} | ConvertTo-Json

$wf1 = Invoke-RestMethod -Method Post -Uri "$n8nUrl/webhook/it-offboard" -Headers $headers -ContentType "application/json" -Body $body -TimeoutSec 20
Test-Check "WF-01 completes 5-system atomic revocation (5/5)" ((-not $wf1.idempotent_replay) -and ($wf1.run.status -eq "revoked_complete") -and ($wf1.run.systems_revoked -eq 5))

$replay = Invoke-RestMethod -Method Post -Uri "$n8nUrl/webhook/it-offboard" -Headers $headers -ContentType "application/json" -Body $body -TimeoutSec 20
Test-Check "Idempotent replay guard blocks duplicate webhook" ($replay.idempotent_replay -and ($replay.duplicate_revocations -eq 0))

$runId = $wf1.run.run_id
$cmp = Invoke-RestMethod -Uri "$hubUrl/api/v1/offboardings/$runId/compliance-report?format=json" -Headers $headers -TimeoutSec 15
Test-Check "Compliance JSON export returns 5 evidence rows & valid chain" ($cmp.cryptographic_proof.chain_verification.valid -and ($cmp.revocation_evidence.Count -eq 5))

$chain = Invoke-RestMethod -Uri "$hubUrl/api/v1/audit/verify" -Headers $headers -TimeoutSec 15
Test-Check "SHA-256 hash-chained audit ledger verifies intact" ($chain.valid -and ($chain.entries_verified -gt 0))

$tamper = Invoke-RestMethod -Uri "$hubUrl/api/v1/audit/verify?simulate_tamper_seq=1" -Headers $headers -TimeoutSec 15
Test-Check "Dry-run tamper proof detects simulated mutation at seq 1" ((-not $tamper.valid) -and $tamper.tamper_detected -and ($tamper.broken_seq_id -eq 1))

$wd = Invoke-RestMethod -Method Post -Uri "$n8nUrl/webhook/it-offboard-watchdog" -Headers $headers -TimeoutSec 15
Test-Check "WF-03 SLA watchdog scan returns healthy & valid chain" ($wd.hub_healthy -and $wd.chain_valid)

Write-Output "========================================="
Write-Output "PowerShell Verification: $passed passed, $failed failed (total $($passed + $failed))"
Write-Output "========================================="
if ($failed -gt 0) { exit 1 }
