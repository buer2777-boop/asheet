# Run from the repository root with PowerShell 7 and the MSVC Rust toolchain.
param([string]$OutputDir = 'dist')
$ErrorActionPreference = 'Stop'
cargo build --locked --release
if ($LASTEXITCODE) { throw 'Build failed' }
# Isolate each build from files left by older releases.
$stage = Join-Path $OutputDir ("stage-" + [guid]::NewGuid().ToString("N"))
$archive = Join-Path $OutputDir 'asheet-win-x64.zip'
$licenses = Join-Path $stage 'licenses'
New-Item -ItemType Directory -Force $licenses | Out-Null
$target = if ($env:CARGO_TARGET_DIR) { $env:CARGO_TARGET_DIR } else { 'target' }
Copy-Item "$target/release/asheet.exe", LICENSE, scripts/skills/asheet/SKILL.md, examples/sales.asheet, examples/sales-en.asheet, examples/sales-schema.json, specs/m3.md, scripts/m3-smoke.ps1, tests/sales.json, specs/decimal-v1.md, specs/m2.md, scripts/m2-smoke.ps1, scripts/smoke.ps1 -Destination $stage
(Get-Content specs/asheet-0.2.md -Raw).Replace('../examples/', './').Replace('../tests/', './') | Set-Content "$stage/asheet-0.2.md" -Encoding utf8
$rustDocs = Join-Path (rustc --print sysroot) 'share/doc/rust'
Copy-Item "$rustDocs/COPYRIGHT-library.html" $licenses
Copy-Item "$rustDocs/licenses/MIT.txt" "$licenses/rust-MIT.txt"
$meta = cargo metadata --locked --format-version 1 --filter-platform x86_64-pc-windows-msvc | ConvertFrom-Json
if ($LASTEXITCODE) { throw 'Cargo metadata failed' }
foreach ($pkg in $meta.packages) {
    if (!$pkg.source) { continue }
    $folder = Split-Path $pkg.manifest_path
    $notices = Get-ChildItem -LiteralPath $folder -File | Where-Object { $_.Name -match '^(LICENSE|LICENCE|COPYING|NOTICE)' }
    if (!$notices) {throw "Missing license for $($pkg.name)"}
    foreach ($notice in $notices) {
        Copy-Item -LiteralPath $notice.FullName -Destination "$licenses/$($pkg.name)-$($pkg.version)-$($notice.Name).txt"
    }
}
Compress-Archive -Path "$stage/*" -DestinationPath $archive -Force
$hash = Get-FileHash $archive -Algorithm SHA256
"$($hash.Hash.ToLowerInvariant())  asheet-win-x64.zip" | Set-Content -LiteralPath "$archive.sha256" -Encoding ascii
$hash
