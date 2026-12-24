# Exercise independent CLI processes against a disposable workbook, without touching user data.
param([string]$Folder = '.')
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $Folder).Path
$exe = Join-Path $root 'asheet.exe'
$source = Join-Path $root 'sales.asheet'
$original = (Get-FileHash $source).Hash
$previous = $env:ASHEET_HOME
$oldConsole = [Console]::OutputEncoding
$oldPipe = $OutputEncoding
$tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath())
$testName = "ASheet-M3-" + [guid]::NewGuid().ToString('N')
$work = Join-Path $tempRoot $testName
New-Item -ItemType Directory -Path $work | Out-Null
function Invoke-ManagedSheet($Request) {
    $Request.book = 'sales-demo'
    $raw = $Request | ConvertTo-Json -Depth 12 -Compress | & $exe request
    if ($LASTEXITCODE) { throw "Request failed $($Request.op)" }
    $raw | ConvertFrom-Json
}
try {
    $OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    $env:ASHEET_HOME = Join-Path $work '数据 目录'
    $version = & $exe version --json | ConvertFrom-Json
    $import = & $exe import $source --book sales-demo | ConvertFrom-Json
    if ($LASTEXITCODE -or $import.revision -ne 1 -or !(Test-Path -LiteralPath $import.storage)) {throw 'import'}
    $changes = @(@{key='002';field='quantity';expect=@{number='200'};set=@{number='180'}})
    $p = Invoke-ManagedSheet @{op='preview';baseRevision=1;changes=$changes}
    $before = Invoke-ManagedSheet @{op='describe'}
    if ($before.revision -ne 1 -or $p.derived[1].after -cne '19400.00') {throw 'preview'}
    $req = @{op='commit';previewId=$p.previewId;baseRevision=1;requestId='change-42'}
    $first = Invoke-ManagedSheet $req
    $again = Invoke-ManagedSheet $req
    if ($first.revision -ne 2 -or ($first | ConvertTo-Json -Depth 12) -cne ($again | ConvertTo-Json -Depth 12)) {throw 'retry'}
    $explain = Invoke-ManagedSheet @{op='explain';summary='total_revenue';key='002';depth=2}
    if ($explain.explanation.delta -cne '-600.00' -or $explain.explanation.inputs[0].inputs[0].delta -cne '-20') {throw 'explanation'}
    $undo = Invoke-ManagedSheet @{op='revert';targetRevision=2;baseRevision=2}
    if ($undo.derived[1].after -cne '20000.00') {throw 'undo'}
    $restored = Invoke-ManagedSheet @{op='commit';previewId=$undo.previewId;baseRevision=2;requestId='undo-42'}
    $history = Invoke-ManagedSheet @{op='history'}
    $head = Invoke-ManagedSheet @{op='describe'}
    if ($head.revision -ne 3 -or $restored.revision -ne 3 -or $head.summaries.total_revenue -cne '20000.00' -or $history.entries.Count -ne 3 -or $history.entries[0].undoOf -ne 2) {throw 'history'}
    $arch = Join-Path $work '版本 2.asheet'
    $null = & $exe export sales-demo $arch --revision 2
    if ($LASTEXITCODE) {throw 'snapshot'}
    $past = & $exe calculate $arch | ConvertFrom-Json
    if ($past.summary.total_revenue -cne '19400.00') {throw 'reopen'}
    $csv = Join-Path $work '销售.csv'
    $schema = Join-Path $work 'schema.json'
    '{"primary":"id","types":{"quantity":"integer","price":"decimal(18,2)","revenue":"decimal(20,2)"}}' | Set-Content $schema -Encoding UTF8
    $out = & $exe export sales-demo $csv --revision 2 --csv --results --safe | ConvertFrom-Json
    if ($LASTEXITCODE -or !$out.safe) {throw 'CSV export'}
    $null = & $exe import-csv $csv --schema $schema --book csv-demo
    if ($LASTEXITCODE) {throw 'CSV import'}
    $row = '{"op":"read","book":"csv-demo","key":"002","fields":["product","revenue"]}' | & $exe request | ConvertFrom-Json
    if ($LASTEXITCODE -or $row.rows[0].product -cne '产品 B' -or $row.rows[0].revenue -cne '5400.00') {throw 'CSV data'}
    $formulas = Join-Path $work '函数.asheet'
    $data = [IO.File]::ReadAllText($source).Replace('quantity * price','IF(quantity=0,0,ROUND(quantity * price,2))')
    [IO.File]::WriteAllText($formulas,$data.TrimEnd()+"\navg = AVERAGE(revenue)\nlo = MIN(revenue)\nhi = MAX(revenue)\nn = COUNT(revenue)\n".Replace('\n',[Environment]::NewLine),[Text.UTF8Encoding]::new($false))
    $calc = & $exe calculate $formulas | ConvertFrom-Json
    if ($LASTEXITCODE -or $calc.summary.n -cne '3' -or $calc.summary.lo -cne '2000.00' -or $calc.summary.hi -cne '12000.00' -or !$calc.summary.avg) {throw 'aggregate functions'}
    if ((Get-FileHash $source).Hash -ne $original) {throw 'source changed'}
    [ordered]@{engine=$version;revisions=@(1,2,3);retrySameReceipt=$true;historyEntries=$history.entries.Count;committed=$past.summary.total_revenue;restored=$head.summaries.total_revenue;delta=$explain.explanation.delta;csvRow=$row.rows[0];functions=$calc.summary;sourceUnchanged=$true;passed=$true} | ConvertTo-Json -Depth 8
} finally {
    $env:ASHEET_HOME = $previous
    [Console]::OutputEncoding = $oldConsole
    $OutputEncoding = $oldPipe
    $actual = (Resolve-Path -LiteralPath $work).Path
    if ($actual -eq [IO.Path]::GetFullPath((Join-Path $tempRoot $testName))) {
        Remove-Item -LiteralPath $actual -Recurse -Force
    }
}
