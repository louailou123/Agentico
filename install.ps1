# Installs Agentico from this folder: its own Python environment in .venv and a
# Start menu shortcut. Nothing is installed for other users or needs an administrator.
#
#   powershell -ExecutionPolicy Bypass -File install.ps1
#
# Run it again after an update. Keep the folder: Agentico runs from it.
param(
    [string]$Shortcuts = [Environment]::GetFolderPath('Programs'),
    [switch]$NoShortcut
)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$venv = Join-Path $root '.venv'
$python = Join-Path $venv 'Scripts\python.exe'

function Invoke-Step([string]$What, [scriptblock]$Command) {
    Write-Host $What
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit code $LASTEXITCODE)." }
}

$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not (Test-Path $python)) {
    if ($uv) {
        Invoke-Step 'Making the Python environment' { uv venv --quiet --python 3.12 $venv }
    } else {
        $launcher = Get-Command py -ErrorAction SilentlyContinue
        $version = $null
        if ($launcher) {
            $found = (& py --list) -join "`n"
            $version = @('3.12', '3.13') | Where-Object { $found -match [regex]::Escape($_) } | Select-Object -First 1
        }
        if (-not $version) {
            throw 'Agentico needs Python 3.12 or 3.13. Get it from https://www.python.org/downloads/ and run this again.'
        }
        Invoke-Step "Making the Python $version environment" { & py "-$version" -m venv $venv }
    }
}

if ($uv) {
    Invoke-Step 'Installing Agentico (about 400 MB the first time)' { uv pip install --quiet --python $python -e $root }
} else {
    Invoke-Step 'Installing Agentico (about 400 MB the first time)' {
        & $python -m pip install --quiet --disable-pip-version-check -e $root
    }
}

$app = Join-Path $venv 'Scripts\agentico.exe'
if (-not $NoShortcut) {
    $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $Shortcuts 'Agentico.lnk'))
    $link.TargetPath = $app
    $link.WorkingDirectory = $root
    $link.IconLocation = Join-Path $root 'src\agentico\assets\agentico.ico'
    $link.Description = 'Tell your PC what to do'
    $link.Save()
    Write-Host 'Done. Open Agentico from the Start menu.'
} else {
    Write-Host "Done. Start it with $app"
}
