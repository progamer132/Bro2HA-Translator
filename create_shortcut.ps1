# Creates a "Bro2HA Translator" shortcut with the app icon.
# Usage: right-click create_shortcut.bat > Run, or run this file with PowerShell.
# The shortcut goes to the Desktop. The app folder is wherever this script lives.

$appDir = Split-Path -Parent $MyInvocation.MyCommand.Path
# Use the real interpreter (not the Microsoft Store alias): ask Python where it lives.
$python = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
if (-not $python) {
    Write-Host "Python was not found. Install Python 3.10+ from python.org and tick 'Add to PATH'." -ForegroundColor Red
    exit 1
}
$realPython = (& $python -c "import sys; print(sys.executable)").Trim()
if (-not $realPython -or -not (Test-Path $realPython)) {
    Write-Host "This Python is the Microsoft Store stub. Install Python 3.10+ from python.org (Add to PATH) and run again." -ForegroundColor Red
    exit 1
}
$pythonw = Join-Path (Split-Path -Parent $realPython) "pythonw.exe"
if (-not (Test-Path $pythonw)) { $pythonw = $realPython }

$desktop = [Environment]::GetFolderPath("Desktop")
$lnkPath = Join-Path $desktop "Bro2HA Translator.lnk"

$shell = New-Object -ComObject WScript.Shell
$lnk = $shell.CreateShortcut($lnkPath)
$lnk.TargetPath = $pythonw
$lnk.Arguments = '"' + (Join-Path $appDir "app.py") + '"'
$lnk.WorkingDirectory = $appDir
$lnk.IconLocation = (Join-Path $appDir "icon.ico") + ",0"
$lnk.Description = "Bro2HA Translator - live speech translation"
$lnk.Save()

Write-Host "Shortcut created: $lnkPath" -ForegroundColor Green
