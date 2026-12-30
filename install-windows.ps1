<#
Installs Freefall for Windows from this folder: Drive mode, voice, and its shortcuts.

Easiest: double-click "Install Freefall.cmd" in this folder: a window that runs this script. If
Windows asks whether an installer may make changes, choose Yes. Or in PowerShell, also as administrator:

  cd C:\FreefallProject\freefall-main
  powershell -ExecutionPolicy Bypass -File .\install-windows.ps1

Run Freefall itself normally, never as administrator.
Options: -NoVoice (skip the 670 MB speech model), -NoKey (ask nothing: no AI choice, no start).
#>
param([switch]$NoVoice, [switch]$NoKey, [string]$InstallDir = "$env:LOCALAPPDATA\Freefall")

$ErrorActionPreference = 'Stop'
$Root = $PSScriptRoot

function Write-Step([string]$Text) { Write-Host "`n==> $Text" -ForegroundColor Cyan }
function Stop-Install([string]$Text) { Write-Host "`n$Text" -ForegroundColor Red; exit 1 }
function Assert-Exit([string]$What) { if ($LASTEXITCODE -ne 0) { Stop-Install "$What failed (exit code $LASTEXITCODE). See the lines above." } }
function Update-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
        [Environment]::GetEnvironmentVariable('Path', 'User') + ";$env:USERPROFILE\.cargo\bin"
}
function Test-Command([string]$Name) { [bool](Get-Command $Name -ErrorAction SilentlyContinue) }
function Install-Package([string]$Id, [string[]]$More) {
    if (-not (Test-Command winget)) { Stop-Install "winget is missing. Install 'App Installer' from the Microsoft Store, then run this again." }
    Write-Host 'If Windows asks whether an installer may make changes, choose Yes.'
    winget install --id $Id --exact --source winget --accept-package-agreements --accept-source-agreements @More
    Assert-Exit "Installing $Id"
    Update-Path
}
function Get-Python {
    if (Test-Command py) {
        foreach ($v in '3.13', '3.12') {
            $found = & cmd /c "py -$v -c ""import sys; print(sys.executable)"" 2>nul"
            if ($LASTEXITCODE -eq 0 -and $found) { return "$found".Trim() }
        }
    }
    $direct = "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe"
    if (Test-Path $direct) { return $direct }
}
function Test-BuildTools {
    $vswhere = "${env:ProgramFiles(x86)}\Microsoft Visual Studio\Installer\vswhere.exe"
    (Test-Path $vswhere) -and [bool](& $vswhere -latest -products '*' -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath)
}

# An administrator password of another account would install for that account.
$me = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$atScreen = (Get-CimInstance Win32_ComputerSystem).UserName
if ($atScreen -and $atScreen -ne $me) {
    Stop-Install "This window runs as $me, but $atScreen is signed in, so Freefall would be installed for the wrong person.`
Double-click 'Install Freefall.cmd' instead, without administrator mode."
}

Write-Step 'Checking what is already installed'
Update-Path
if (-not (Test-BuildTools)) {
    Write-Host 'Microsoft C++ Build Tools are missing. Installing them (several GB)...'
    Install-Package 'Microsoft.VisualStudio.2022.BuildTools' @('--override', '--wait --passive --add Microsoft.VisualStudio.Workload.VCTools --includeRecommended')
}
if (-not (Test-Command cargo)) { Install-Package 'Rustlang.Rustup' @() }
$Python = Get-Python
if (-not $Python) { Install-Package 'Python.Python.3.13' @(); $Python = Get-Python }
if (-not $Python) { Stop-Install 'Python 3.13 was installed but cannot be found. Close PowerShell, open it again and rerun this script.' }
Write-Host "Build tools, Rust and Python are ready ($Python)."

$App = Join-Path $InstallDir 'app'
$Venv = Join-Path $InstallDir 'brain'
$VenvPython = Join-Path $Venv 'Scripts\python.exe'
$running = Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith("$InstallDir\", 'OrdinalIgnoreCase') }
if ($running) { Stop-Install 'Freefall is running. Close its window, then run this script again.' }

Write-Step 'Building the Windows client'
$flags = $env:RUSTFLAGS
$env:RUSTFLAGS = '-C target-feature=+crt-static'
cargo build --release --locked --manifest-path "$Root\clients\Cargo.toml" -p freefall-windows
$env:RUSTFLAGS = $flags
Assert-Exit 'Building the client'

Write-Step 'Installing the Freefall brain'
New-Item -ItemType Directory -Force $App | Out-Null
if (-not (Test-Path $VenvPython)) { & $Python -m venv $Venv; Assert-Exit 'Creating the Python environment' }
$pip = @('-m', 'pip', 'install', '--quiet', '--disable-pip-version-check')
& $VenvPython @pip --require-hashes --no-deps --only-binary=:all: -r "$Root\scripts\brain-lock-windows.txt"
Assert-Exit 'Installing the dependencies'
# Built from a copy, so nothing is left in this folder; reinstalled even at the same version.
$source = Join-Path ([IO.Path]::GetTempPath()) "freefall-source-$PID"
New-Item -ItemType Directory $source | Out-Null
try {
    Copy-Item "$Root\pyproject.toml", "$Root\README.md", "$Root\LICENSE" $source
    Copy-Item "$Root\src" $source -Recurse
    $extra = if ($NoVoice) { '' } else { '[local-stt,voice]' }
    & $VenvPython @pip "$source$extra"
    Assert-Exit 'Installing the brain'
    & $VenvPython @pip --no-deps --force-reinstall $source
    Assert-Exit 'Installing the brain'
} finally { Remove-Item $source -Recurse -Force }
Copy-Item "$Root\clients\target\release\freefall-windows.exe", "$Root\clients\windows\talk.py", "$Root\clients\windows\app.py", "$Root\clients\windows\freefall.ico", "$Root\clients\windows\choose-model.ps1" $App -Force

if (-not $NoVoice) {
    Write-Step 'Downloading the speech model (670 MB, once). Your voice stays on this computer.'
    & $VenvPython -m freefall.cli speech-model install parakeet:v3 | Out-Null
    Assert-Exit 'Downloading the speech model'
}

Write-Step 'Adding Freefall to the Start menu and the desktop'
$shell = New-Object -ComObject WScript.Shell
$menu = Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs'
$link = $shell.CreateShortcut((Join-Path $menu 'Freefall.lnk'))
$link.TargetPath = Join-Path $Venv 'Scripts\pythonw.exe'
$link.Arguments = """$App\app.py"""
$link.WorkingDirectory = $env:USERPROFILE
$link.IconLocation = "$App\freefall.ico"
# Not Ctrl+Alt+letter: on many European keyboards that is AltGr and types a character.
$link.Hotkey = 'CTRL+ALT+F9'
$link.Save()
$Start = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Freefall.lnk'
Copy-Item (Join-Path $menu 'Freefall.lnk') $Start -Force
# Shortcuts of an earlier version: the window does both now.
Remove-Item (Join-Path $menu 'Freefall (type).lnk'), (Join-Path $menu 'Freefall - choose AI.lnk') -ErrorAction SilentlyContinue

$chosen = $true
if (-not $NoKey) {
    Write-Step 'Choosing the AI'
    & powershell -NoProfile -ExecutionPolicy Bypass -File "$App\choose-model.ps1" -InstallDir $InstallDir
    $chosen = $LASTEXITCODE -eq 0
}

Write-Host "`nFreefall is installed in $InstallDir" -ForegroundColor Green
Write-Host 'Start it: double-click Freefall on the desktop, or press Ctrl+Alt+F9.'
if (-not $NoVoice) { Write-Host 'Then hold F9 and say what you want.' }
Write-Host 'Esc twice stops it. Everything else is in its settings.'
if ($chosen -and -not $NoKey -and (Read-Host 'Press Enter to start Freefall now, or type n and Enter to finish') -notmatch '^\s*n') {
    # Through Explorer, so it starts without administrator rights and sees a key saved above.
    explorer.exe $Start
}
