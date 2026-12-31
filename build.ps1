param(
    [switch]$SkipTests
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
$PythonCandidates = @(
    (Join-Path $Root ".venv\Scripts\python.exe"),
    (Join-Path (Split-Path $Root -Parent) ".venv\Scripts\python.exe")
)
$Python = $PythonCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (-not $Python) {
    $Python = "python"
}

Set-Location -LiteralPath $Root

if (-not $SkipTests) {
    Write-Host "[1/4] Running unit and UI tests..."
    & $Python -m unittest discover -s tests
    if ($LASTEXITCODE -ne 0) {
        throw "Tests failed; build stopped."
    }
}

Write-Host "[2/4] Generating application icon..."
& $Python (Join-Path $Root "tools\generate_icon.py")
if ($LASTEXITCODE -ne 0) {
    throw "Icon generation failed; build stopped."
}

Write-Host "[3/4] Building 你好，世界 with PyInstaller..."
& $Python -m PyInstaller --noconfirm --clean (Join-Path $Root "YiXuan.spec")
if ($LASTEXITCODE -ne 0) {
    throw "PyInstaller build failed."
}

$Exe = Join-Path $Root "dist\你好，世界\你好，世界.exe"
if (-not (Test-Path -LiteralPath $Exe)) {
    throw "Build completed without producing $Exe"
}

Write-Host "[4/4] Build complete: $Exe"