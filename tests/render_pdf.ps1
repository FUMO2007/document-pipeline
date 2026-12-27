param(
    [Parameter(Mandatory = $true)][string]$InputPdf,
    [Parameter(Mandatory = $true)][string]$OutPng,
    [int]$Page = 0,
    [int]$Width = 1240
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime]
$null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$methods = [System.WindowsRuntimeSystemExtensions].GetMethods()
$opMethod = $methods | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
$actionMethod = $methods | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' } | Select-Object -First 1
function AwaitOp($op, $type) {
    $task = $opMethod.MakeGenericMethod($type).Invoke($null, @($op))
    $task.Wait(-1) | Out-Null
    $task.Result
}
function AwaitAction($op) {
    $task = $actionMethod.Invoke($null, @($op))
    $task.Wait(-1) | Out-Null
}
$tempPdf = Join-Path $env:TEMP ('docpipe-render-' + [guid]::NewGuid().ToString('N') + '.pdf')
Copy-Item -LiteralPath $InputPdf -Destination $tempPdf -Force
try {
    $file = AwaitOp ([Windows.Storage.StorageFile]::GetFileFromPathAsync($tempPdf)) ([Windows.Storage.StorageFile])
    $doc = AwaitOp ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($file)) ([Windows.Data.Pdf.PdfDocument])
    $pageObj = $doc.GetPage($Page)
    $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    $opts = New-Object Windows.Data.Pdf.PdfPageRenderOptions
    $opts.DestinationWidth = $Width
    AwaitAction ($pageObj.RenderToStreamAsync($stream, $opts))
    $stream.Seek(0)
    $inStream = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($stream)
    $out = [System.IO.File]::Create($OutPng)
    $inStream.CopyTo($out)
    $out.Close(); $inStream.Close()
    Write-Output "rendered $OutPng"
}
finally {
    Remove-Item -LiteralPath $tempPdf -Force -ErrorAction SilentlyContinue
}
