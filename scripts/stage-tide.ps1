param([Parameter(Mandatory)][string]$TideRoot)
$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot
$dest=Join-Path (Resolve-Path $TideRoot) 'desktop/vendor/asheet'
if (!(Test-Path "$TideRoot/desktop/main.cjs")) { throw 'Expected Tide desktop source tree' }
$stage=Join-Path $root 'dist/asheet-win-x64'
if ((Get-FileHash "$stage/asheet.exe").Hash -ne (Get-FileHash "$root/target/release/asheet.exe").Hash) {throw 'Run scripts/package.ps1 first'}
Push-Location "$root/adapters/tide"
try {
    npm test
    if ($LASTEXITCODE) {throw 'SDK verification failed'}
    New-Item -ItemType Directory -Force "$dest/licenses" | Out-Null
    Copy-Item "$stage/asheet.exe","$stage/sales.asheet",'lib/index.js' -Destination $dest
    Copy-Item "$stage/licenses/*" -Destination "$dest/licenses"
    Get-FileHash "$dest/asheet.exe","$dest/index.js"
} finally { Pop-Location }
