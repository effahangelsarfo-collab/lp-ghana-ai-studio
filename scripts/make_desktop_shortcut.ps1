# Create a Desktop .lnk shortcut that launches the frozen LP Ghana AI app.
$ErrorActionPreference = "Stop"
$exe = "C:\Users\DELL\Desktop\LPGhanaAI.exe"
if (-not (Test-Path $exe)) {
    Write-Host "ERROR: $exe not found. Deploy the exe to the Desktop first."
    exit 1
}
$WshShell = New-Object -ComObject WScript.Shell
$lnkPath = Join-Path $env:USERPROFILE "Desktop\LP Ghana AI.lnk"
$lnk = $WshShell.CreateShortcut($lnkPath)
$lnk.TargetPath = $exe
$lnk.WorkingDirectory = "C:\Users\DELL\Desktop"
$lnk.Description = "LP Ghana AI - Unified Control Application (all projects)"
$lnk.Save()
Write-Host "Shortcut created at: $lnkPath"
