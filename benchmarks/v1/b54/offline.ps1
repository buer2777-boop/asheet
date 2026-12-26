# Offline B54-v2 only. Does not start any model client.
param([string]$RunId = (Get-Date -Format 'yyyyMMdd-HHmmss'))
$ErrorActionPreference = 'Stop'
if ($RunId -notmatch '^[A-Za-z0-9_-]+$') { throw 'Invalid run name' }
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '../../..')).Path
Push-Location -LiteralPath $root
try {
    if (Test-Path -LiteralPath '.tools/local.ps1') { . .\.tools\local.ps1 }
    $dest = Join-Path $root "target/B54-$RunId"
    New-Item -ItemType Directory -Path $dest | Out-Null
    $data = Join-Path $dest 'sources'
    $lab = Join-Path $dest 'lab'
    $proof = Join-Path $dest 'controls'
    function Invoke-B54OfflineStep([string]$ScriptName, [string[]]$Arguments) {
        python -B (Join-Path $PSScriptRoot "$ScriptName.py") @Arguments
        if ($LASTEXITCODE -ne 0) { throw "Failed B54 offline stage $ScriptName" }
    }
    cargo build --offline --locked --release --bin asheet
    if ($LASTEXITCODE -ne 0) { throw 'Release build failed' }
    Invoke-B54OfflineStep 'generate' @($data)
    Invoke-B54OfflineStep 'prepare' @($data,$lab)
    Invoke-B54OfflineStep 'control' @($data,$lab,$proof)
    Invoke-B54OfflineStep 'isolation' @($lab,(Join-Path $lab 'isolation.json'))
    Invoke-B54OfflineStep 'audit' @($data,$lab,$proof,(Join-Path $dest 'validation.json'))
    Write-Output $dest
} finally {
    Pop-Location
}
