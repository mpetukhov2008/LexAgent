$ErrorActionPreference = 'Stop'
$taskSource = Split-Path -Parent $PSScriptRoot
$taskTemp = Join-Path ([IO.Path]::GetTempPath()) ('dovod-zip-' + [Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $taskTemp | Out-Null
$taskArchive = Join-Path $taskTemp 'Dovod.zip'
# Reproduce Explorer's doubly nested GitHub ZIP path under a Cyrillic user directory.
$taskGithubFolder = 'LexAgent-' + ('a' * 40)
$taskOuter = Join-Path (Join-Path $taskTemp 'Михаил') $taskGithubFolder
New-Item -ItemType Directory -Path $taskOuter | Out-Null
$taskExtracted = Join-Path $taskOuter $taskGithubFolder
& git -C $taskSource archive --format=zip --output $taskArchive HEAD
if ($LASTEXITCODE -ne 0) { throw 'Could not create source ZIP.' }
Expand-Archive -LiteralPath $taskArchive -DestinationPath $taskExtracted
foreach ($taskName in @('START_DOVOD.cmd','START_HERE.txt','README.md')) {
    if (-not (Test-Path -LiteralPath (Join-Path $taskExtracted $taskName))) { throw ('ZIP missing ' + $taskName) }
}
$taskEntry = Join-Path $taskExtracted 'START_DOVOD.cmd'
$env:DOVOD_NO_PAUSE = '1'
& $taskEntry -PrivatePython -SmokeTest -NoBrowser -RequireOcr -Port 0
if ($LASTEXITCODE -ne 0) { throw 'First ZIP startup failed.' }
$taskManifest = Get-Content -LiteralPath (Join-Path $taskExtracted 'scripts\windows-python.json') -Raw | ConvertFrom-Json
$taskRuntime = Join-Path $taskExtracted ('data\python-' + $taskManifest.version)
if (-not (Test-Path -LiteralPath (Join-Path $taskRuntime 'libs\python314.lib') -PathType Leaf)) {
    throw 'Private Python archive extraction is incomplete.'
}
$taskEnv = Join-Path $taskExtracted '.env'
Add-Content -LiteralPath $taskEnv -Value '# User settings must survive repeated startup.' -Encoding utf8
$taskBefore = (Get-FileHash -LiteralPath $taskEnv -Algorithm SHA256).Hash
& $taskEntry -SmokeTest -NoBrowser -RequireOcr -Port 0
if ($LASTEXITCODE -ne 0) { throw 'Repeated ZIP startup failed.' }
if ((Get-FileHash -LiteralPath $taskEnv -Algorithm SHA256).Hash -ne $taskBefore) {
    throw 'Repeated startup changed user settings.'
}
Write-Host 'ZIP startup, private Python, dependencies, real OCR, Cyrillic path and preserved .env: passed.'
$env:REQUIRE_OCR = '1'
Push-Location -LiteralPath $taskExtracted
try {
    & '.venv\Scripts\python.exe' -m pytest -q tests/test_research_completion.py -k real_scan_ocr
    if ($LASTEXITCODE -ne 0) { throw 'Real OCR in the extracted ZIP failed.' }
} finally { Pop-Location }
