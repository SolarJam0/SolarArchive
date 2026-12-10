# SPDX-License-Identifier: GPL-3.0-only
# Run only when the user chooses to set up this local copy of SolarArchive.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$root = $PSScriptRoot
$runtime = Join-Path $root 'runtime'
$stage = $null
$downloads = $null
$lockHandle = $null
function Get-CheckedFile($url, $destination, $expected) {
    $uri = [Uri]$url
    if ($uri.Scheme -ne 'https' -or $uri.Host -notin @('www.python.org','files.pythonhosted.org')) {
        throw "Unexpected download origin: $url"
    }
    Write-Host "Downloading $(Split-Path $destination -Leaf)..."
    Invoke-WebRequest -UseBasicParsing -Uri $uri -OutFile $destination
    if ((Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expected) {
        throw "SHA-256 mismatch: $destination. No downloaded code will be run."
    }
}
try {
    if (-not [Environment]::Is64BitOperatingSystem -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
        throw 'This setup requires Windows x64 and 64-bit PowerShell.'
    }
    $lockHandle = [IO.File]::Open((Join-Path $root '.setup.lock'), 'OpenOrCreate', 'ReadWrite', 'None')
    if ((Test-Path -LiteralPath (Join-Path $runtime 'ready.txt')) -and (Test-Path -LiteralPath (Join-Path $runtime 'pythonw.exe'))) { exit 0 }
    if (Test-Path -LiteralPath $runtime) { throw 'A runtime folder already exists but is incomplete. Close SolarArchive, rename only the runtime folder, and retry. Do not move or delete archive_data.' }
    Write-Host 'SolarArchive RC3 - first-run online setup' -ForegroundColor Yellow
    Write-Host 'This downloads about 100 MB of Python and application libraries from Python.org and PyPI.'
    Write-Host 'No account, subscription, global Python installation, or administrator rights are required for this setup.'
    Write-Host 'The downloaded libraries have their own licenses. No private archive content is uploaded.'
    if ((Read-Host 'Continue? [Y/N]') -notmatch '^(y|yes)$') { exit 1 }
    $manifest = Get-Content -LiteralPath (Join-Path $root 'runtime-lock.json') -Raw | ConvertFrom-Json
    $downloads = Join-Path ([IO.Path]::GetTempPath()) ('SolarArchive-download-' + [Guid]::NewGuid().ToString('N'))
    $stage = Join-Path $root ('.runtime-stage-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $downloads,$stage | Out-Null
    $pythonZip = Join-Path $downloads $manifest.python.filename
    Get-CheckedFile $manifest.python.url $pythonZip $manifest.python.sha256
    foreach ($wheel in $manifest.wheels) {
        $index = 'https://pypi.org/pypi/{0}/{1}/json' -f $wheel.name,$wheel.version
        $metadata = Invoke-RestMethod -Uri $index
        $file = @($metadata.urls | Where-Object { $_.filename -eq $wheel.filename -and $_.digests.sha256 -eq $wheel.sha256 })
        if ($file.Count -ne 1) { throw "Pinned PyPI file unavailable: $($wheel.filename)" }
        Get-CheckedFile $file[0].url (Join-Path $downloads $wheel.filename) $wheel.sha256
    }
    # Verify all downloads before executing the interpreter. Extract only the pinned Python archive.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [IO.Compression.ZipFile]::ExtractToDirectory($pythonZip, $stage)
    $python = Join-Path $stage 'python.exe'
    & $python (Join-Path $root 'install_runtime.py') $stage $downloads (Join-Path $root 'runtime-lock.json')
    if ($LASTEXITCODE -ne 0) { throw 'Local wheel installation failed.' }
    $oldQt = $env:QT_QPA_PLATFORM
    try {
        $env:QT_QPA_PLATFORM = 'offscreen'
        & $python -c 'import PySide6, PIL, watchdog, sqlite3; from PySide6.QtWidgets import QApplication; a=QApplication([]); import main'
        if ($LASTEXITCODE -ne 0) { throw 'Runtime import/Qt smoke test failed. If Windows reports missing MSVC runtime DLLs, install the official Microsoft x64 redistributable from https://learn.microsoft.com/en-us/cpp/windows/latest-supported-vc-redist and retry.' }
    } finally { $env:QT_QPA_PLATFORM = $oldQt }
    Set-Content -LiteralPath (Join-Path $stage 'ready.txt') -Value 'RC3 online runtime 1' -Encoding ASCII
    [IO.Directory]::Move($stage, $runtime)
    $stage = $null
    Write-Host 'Setup complete. SolarArchive can now run offline.' -ForegroundColor Green
    exit 0
} catch {
    Write-Host $_ -ForegroundColor Red
    exit 1
} finally {
    if ($null -ne $lockHandle) { $lockHandle.Dispose() }
    if ($stage -and (Test-Path -LiteralPath $stage)) { Remove-Item -LiteralPath $stage -Recurse -Force -ErrorAction SilentlyContinue }
    if ($downloads -and (Test-Path -LiteralPath $downloads)) { Remove-Item -LiteralPath $downloads -Recurse -Force -ErrorAction SilentlyContinue }
}
