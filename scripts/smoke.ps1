# Usage from the release directory or point -Folder at a newly extracted archive.
param([string]$Folder = '.')
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $Folder).Path
$exe = Join-Path $root 'asheet.exe'
$sample = Join-Path $root 'sales.asheet'
$out = Join-Path ([System.IO.Path]::GetTempPath()) ("复算 " + [guid]::NewGuid() + ".asheet")
$old = $env:Path
try {
    $env:Path = ''
    $hash = (Get-FileHash $sample).Hash
    $v = & $exe validate $sample | ConvertFrom-Json
    if ($LASTEXITCODE -or !$v.valid -or $v.records -ne 3) {throw 'Validate failed'}
    $a = & $exe calculate $sample
    if ($LASTEXITCODE -or ($a | ConvertFrom-Json).summary.total_revenue -cne '20000.00') {throw 'Calculate failed'}
    & $exe save-as $sample $out
    if ($LASTEXITCODE) {throw 'Save failed'}
    $b = & $exe calculate $out
    if ($LASTEXITCODE -or $b -cne $a -or (Get-FileHash $sample).Hash -ne $hash) {throw 'Roundtrip failed'}
    Write-Output $b
} finally {
    $env:Path = $old
    if (Test-Path -LiteralPath $out) {Remove-Item -LiteralPath $out}
}
