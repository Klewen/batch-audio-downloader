<#
.SYNOPSIS
    Builds Batch Audio Downloader for Windows: portable EXE and (optionally) an installer.

.DESCRIPTION
    1. Creates/updates a virtual environment in .venv and installs pinned dependencies.
    2. Runs the test suite (skip with -SkipTests).
    3. Downloads FFmpeg (LGPL build) and Deno into build\tools (once, reused afterwards).
    4. Runs PyInstaller -> dist\BatchAudioDownloader-<version>-Portable.exe and dist\BatchAudioDownloader\
    5. Copies FFmpeg/Deno into the folder build and compiles the Inno Setup installer
       -> dist\BatchAudioDownloader-<version>-Setup.exe (skip with -SkipInstaller).
    6. Writes dist\SHA256SUMS.txt.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\build.ps1
#>
[CmdletBinding()]
param(
    [switch]$SkipTests,
    [switch]$SkipInstaller,
    [string]$Python = "python"
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

function Invoke-Native {
    # Runs a program and returns its exit code. Output (stdout and stderr) is shown as text.
    # Windows PowerShell 5.1 would otherwise turn harmless stderr output (e.g. pip warnings)
    # into terminating errors when the script output is redirected.
    param([string]$Exe, [string[]]$Arguments)
    $saved = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $Exe @Arguments 2>&1 | ForEach-Object { Write-Host "$_" }
        return $LASTEXITCODE
    } finally {
        $ErrorActionPreference = $saved
    }
}

function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments)
    $code = Invoke-Native $Exe $Arguments
    if ($code -ne 0) { throw "Command failed ($code): $Exe $($Arguments -join ' ')" }
}

function Write-Step([string]$Text) { Write-Host "`n==> $Text" -ForegroundColor Cyan }

# 1. Environment --------------------------------------------------------------------------------
$Venv = Join-Path $Root ".venv"
$Py = Join-Path $Venv "Scripts\python.exe"
if (-not (Test-Path $Py)) {
    Write-Step "Creating virtual environment"
    Invoke-Checked $Python @("-m", "venv", $Venv)
}
Write-Step "Installing dependencies"
if ((Invoke-Native $Py @("-m", "pip", "--version")) -ne 0) {
    Invoke-Checked $Py @("-m", "ensurepip", "--upgrade")  # e.g. virtual environments created by uv
}
Invoke-Checked $Py @("-m", "pip", "install", "--quiet", "--upgrade", "pip")
Invoke-Checked $Py @("-m", "pip", "install", "--quiet", "-r", "requirements-dev.txt")
Invoke-Checked $Py @("-m", "pip", "install", "--quiet", "--no-deps", "-e", ".")
$Version = (& $Py -c "import batch_audio_downloader as m; print(m.__version__)").Trim()
Write-Host "Version $Version"

# 2. Tests -----------------------------------------------------------------------------------------
if (-not $SkipTests) {
    Write-Step "Running tests"
    Invoke-Checked $Py @("-m", "pytest", "-q")
}

# 3. Icon and tools ---------------------------------------------------------------------------------
Write-Step "Rendering icon"
Invoke-Checked $Py @("scripts\make_icon.py")

$Tools = Join-Path $Root "build\tools"
if (-not ((Test-Path "$Tools\ffmpeg\ffmpeg.exe") -and (Test-Path "$Tools\deno\deno.exe"))) {
    Write-Step "Downloading FFmpeg and Deno"
    Invoke-Checked $Py @("-m", "batch_audio_downloader.core.installer", "fetch-tools", "--dest", $Tools)
}

# 4. PyInstaller ------------------------------------------------------------------------------------
Write-Step "Building executables with PyInstaller"
$Dist = Join-Path $Root "dist"
if (Test-Path $Dist) { Remove-Item -Recurse -Force $Dist }
Invoke-Checked $Py @("-m", "PyInstaller", "--noconfirm", "--clean", "--distpath", $Dist,
    "--workpath", (Join-Path $Root "build\pyinstaller"), "packaging\BatchAudioDownloader.spec")

$Portable = Join-Path $Dist "BatchAudioDownloader-$Version-Portable.exe"
Move-Item (Join-Path $Dist "BatchAudioDownloader-Portable.exe") $Portable -Force
$Folder = Join-Path $Dist "BatchAudioDownloader"
New-Item -ItemType Directory -Force (Join-Path $Folder "tools") | Out-Null
Copy-Item -Recurse -Force "$Tools\ffmpeg" (Join-Path $Folder "tools\ffmpeg")
Copy-Item -Recurse -Force "$Tools\deno" (Join-Path $Folder "tools\deno")

# Quick smoke test of both builds (headless self test, no network).
Write-Step "Self-testing the builds"
foreach ($Exe in @($Portable, (Join-Path $Folder "BatchAudioDownloader.exe"))) {
    $Report = Join-Path $env:TEMP ("bad-selftest-" + [guid]::NewGuid() + ".json")
    $DataDir = Join-Path $env:TEMP ("bad-selftest-data-" + [guid]::NewGuid())
    $Proc = Start-Process -FilePath $Exe -ArgumentList @("--data-dir", "`"$DataDir`"", "--self-test", "`"$Report`"") -Wait -PassThru
    if ($Proc.ExitCode -ne 0) {
        if (Test-Path $Report) { Get-Content $Report | Write-Host }
        throw "Self test failed for $Exe (exit $($Proc.ExitCode))"
    }
    Write-Host "  OK  $Exe"
    Remove-Item -Force $Report -ErrorAction SilentlyContinue
    Remove-Item -Recurse -Force $DataDir -ErrorAction SilentlyContinue
}

# 5. Installer ---------------------------------------------------------------------------------------
if (-not $SkipInstaller) {
    $Iscc = @(
        (Get-Command "iscc.exe" -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source),
        "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
        "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
        "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe"
    ) | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
    if (-not $Iscc) {
        Write-Warning "Inno Setup 6 was not found; skipping the installer. Install it with: winget install JRSoftware.InnoSetup"
    } else {
        Write-Step "Compiling the installer with Inno Setup"
        Invoke-Checked $Iscc @("/Qp", "/DAppVersion=$Version", "packaging\installer.iss")
    }
}

# 6. Checksums --------------------------------------------------------------------------------------------
$Artifacts = Get-ChildItem $Dist -File -Filter "*.exe"
$Artifacts | ForEach-Object {
    "{0}  {1}" -f (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower(), $_.Name
} | Set-Content -Encoding ascii (Join-Path $Dist "SHA256SUMS.txt")

Write-Step "Done"
$Artifacts | ForEach-Object { "{0,8:N1} MB  {1}" -f ($_.Length / 1MB), $_.FullName } | Write-Host
