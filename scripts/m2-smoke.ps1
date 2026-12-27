param([string]$Folder = '.', [switch]$English)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path -LiteralPath $Folder).Path
$exe = Join-Path $root 'asheet.exe'
$sample = if ($English) { 'sales-en.asheet' } else { 'sales.asheet' }
$product = if ($English) { 'Product B' } else { '产品 B' }
$source = Join-Path $root $sample
$original = (Get-FileHash $source).Hash
$oldConsole = [Console]::OutputEncoding
$oldPipe = $OutputEncoding
function Invoke-ASheetRequest($Request) {
    $raw = $Request | ConvertTo-Json -Depth 12 -Compress | & $exe request $source
    if ($LASTEXITCODE) { throw 'ASheet request failed' }
    $raw | ConvertFrom-Json
}
try {
    $OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    $info = & $exe describe $source | ConvertFrom-Json
    if (!$info.revision -or $info.summaries.total_revenue -cne '20000.00') {throw 'describe'}
    $find = Invoke-ASheetRequest @{op='find'; revision=$info.revision; filter=@{product=$product}; fields=@('quantity','price'); unique=$true}
    $row = $find.rows[0]
    if ($find.total -ne 1 -or $row.id -cne '002' -or $row.quantity -cne '200' -or $row.price -cne '30.00') {throw 'find'}
    $page = Invoke-ASheetRequest @{op='find'; limit=1}
    $next = Invoke-ASheetRequest @{op='find'; limit=1; cursor=$page.nextCursor}
    if (!$page.truncated -or $next.rows[0].id -cne '002') {throw 'cursor'}
    $changes = @(@{key=$row.id;field='quantity';expect=@{number=$row.quantity};set=@{number='180'}})
    $v = Invoke-ASheetRequest @{op='preview';baseRevision=$info.revision;changes=$changes}
    if ($v.counts.recomputedCells -ne 1 -or $v.counts.recomputedSummaries -ne 1 -or $v.direct[0].after -cne '180' -or $v.derived[0].after -cne '5400.00' -or $v.derived[1].after -cne '19400.00' -or $v.derived[1].delta -cne '-600.00') {throw 'preview'}
    $x = Invoke-ASheetRequest @{op='explain';baseRevision=$info.revision;changes=$changes;summary='total_revenue';key=$row.id;depth=2}
    if ($x.explanation.inputs[0].inputs[0].delta -cne '-20' -or $x.explanation.inputs[0].inputs[1].value -cne '30.00') {throw 'explain'}
    $after = Invoke-ASheetRequest @{op='read';key=$row.id;revision=$info.revision;fields=@('quantity','revenue')}
    if ($after.rows[0].quantity -cne '200' -or $after.rows[0].revenue -cne '6000.00' -or (Get-FileHash $source).Hash -ne $original) {throw 'source changed'}
    [ordered]@{find=$find;pagination=$true;preview=$v;explain=$x.explanation;readAfterPreview=$after;sourceUnchanged=$true} | ConvertTo-Json -Depth 12
} finally {
    [Console]::OutputEncoding = $oldConsole
    $OutputEncoding = $oldPipe
}
