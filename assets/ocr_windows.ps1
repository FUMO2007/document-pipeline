param(
    [Parameter(Mandatory = $true)][string]$InputPath,
    [Parameter(Mandatory = $true)][ValidateSet("image", "pdf")][string]$Mode,
    [string]$Pages = "",
    [string]$Language = "zh-Hans-CN",
    [string]$OutputDir = ""
)

$ErrorActionPreference = "Stop"
$tempInput = $null

try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
    $null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
    $null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
    $null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
    $null = [Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
    $null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType = WindowsRuntime]
    $null = [Windows.Data.Pdf.PdfPageRenderOptions, Windows.Data.Pdf, ContentType = WindowsRuntime]

    $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() |
        Where-Object {
            $_.Name -eq "AsTask" -and
            $_.GetParameters().Count -eq 1 -and
            $_.GetParameters()[0].ParameterType.Name -eq "IAsyncOperation``1"
        })[0]
    $asTaskAction = ([System.WindowsRuntimeSystemExtensions].GetMethods() |
        Where-Object {
            $_.Name -eq "AsTask" -and
            $_.GetParameters().Count -eq 1 -and
            $_.GetParameters()[0].ParameterType.Name -eq "IAsyncAction"
        })[0]

    function Await($winRtTask, $resultType) {
        $asTask = $asTaskGeneric.MakeGenericMethod($resultType)
        $netTask = $asTask.Invoke($null, @($winRtTask))
        $netTask.Wait(-1) | Out-Null
        return $netTask.Result
    }

    function AwaitAction($winRtAction) {
        $netTask = $asTaskAction.Invoke($null, @($winRtAction))
        $netTask.Wait(-1) | Out-Null
    }

    $engine = $null
    if ($Language) {
        try {
            $lang = New-Object Windows.Globalization.Language $Language
            $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
        } catch {
            $engine = $null
        }
    }
    if ($null -eq $engine) {
        foreach ($tag in @("zh-Hans-CN", "zh-Hans", "en-US")) {
            try {
                $lang = New-Object Windows.Globalization.Language $tag
                $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
                if ($null -ne $engine) { break }
            } catch {
                $engine = $null
            }
        }
    }
    if ($null -eq $engine) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
    }
    if ($null -eq $engine) {
        throw "No Windows OCR recognizer is available for the requested language."
    }

    $tempExt = [IO.Path]::GetExtension($InputPath)
    if ([string]::IsNullOrWhiteSpace($tempExt)) {
        $tempExt = if ($Mode -eq "pdf") { ".pdf" } else { ".png" }
    }
    $tempInput = Join-Path $env:TEMP ("docpipe-ocr-" + [Guid]::NewGuid().ToString("N") + $tempExt)
    Copy-Item -LiteralPath $InputPath -Destination $tempInput -Force

    $resultPages = @()
    if ($Mode -eq "image") {
        $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($tempInput)) ([Windows.Storage.StorageFile])
        $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $ocrResult = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $lineText = @()
        foreach ($line in $ocrResult.Lines) {
            $lineText += [string]$line.Text
        }
        $resultPages += [ordered]@{
            page = 1
            text = ($lineText -join "`n")
        }
        $stream.Dispose()
    }
    elseif ($Mode -eq "pdf") {
        $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($tempInput)) ([Windows.Storage.StorageFile])
        $pdf = Await ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($file)) ([Windows.Data.Pdf.PdfDocument])

        $wanted = @()
        if ($Pages) {
            foreach ($part in ($Pages -split ",")) {
                $trimmed = $part.Trim()
                if ($trimmed -match "^\d+$") {
                    $number = [int]$trimmed
                    if ($number -ge 1 -and $number -le [int]$pdf.PageCount) {
                        $wanted += $number
                    }
                }
            }
        } else {
            for ($i = 1; $i -le [int]$pdf.PageCount; $i++) {
                $wanted += $i
            }
        }

        foreach ($number in ($wanted | Select-Object -Unique)) {
            $page = $pdf.GetPage([uint32]($number - 1))
            $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
            $options = New-Object Windows.Data.Pdf.PdfPageRenderOptions
            $width = [Math]::Min(2200.0, [Math]::Max(1200.0, [double]$page.Size.Width * 2.0))
            $height = [double]$page.Size.Height * ($width / [double]$page.Size.Width)
            $options.DestinationWidth = [uint32]$width
            $options.DestinationHeight = [uint32]$height
            AwaitAction ($page.RenderToStreamAsync($stream, $options))
            $stream.Seek(0)
            $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
            $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
            $ocrResult = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            $lineText = @()
            foreach ($line in $ocrResult.Lines) {
                $lineText += [string]$line.Text
            }
            $resultPages += [ordered]@{
                page = $number
                text = ($lineText -join "`n")
            }
            $stream.Dispose()
        }
    }

    $payload = [ordered]@{
        engine = "windows-ocr"
        language = $engine.RecognizerLanguage.LanguageTag
        mode = $Mode
        pages = $resultPages
    }
    $json = $payload | ConvertTo-Json -Depth 6
    if ($OutputDir) {
        if (-not (Test-Path -LiteralPath $OutputDir)) {
            New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null
        }
        $jsonPath = Join-Path $OutputDir "ocr.json"
        [IO.File]::WriteAllText($jsonPath, $json, (New-Object System.Text.UTF8Encoding($false)))
    }
    $bytes = [Text.Encoding]::UTF8.GetBytes($json)
    [Console]::Out.WriteLine("OCR_BASE64=" + [Convert]::ToBase64String($bytes))
    if ($tempInput -and (Test-Path -LiteralPath $tempInput)) {
        Remove-Item -LiteralPath $tempInput -Force
    }
    exit 0
}
catch {
    if ($tempInput -and (Test-Path -LiteralPath $tempInput)) {
        Remove-Item -LiteralPath $tempInput -Force -ErrorAction SilentlyContinue
    }
    $ex = $_.Exception
    while ($null -ne $ex) {
        [Console]::Error.WriteLine("OCR_ERROR: " + $ex.Message)
        $ex = $ex.InnerException
    }
    exit 1
}
