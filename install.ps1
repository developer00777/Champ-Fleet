# Champ Fleet installer: checks prerequisites, creates fleet.json from the example, adds a desktop shortcut.
# Run from the repo folder:  powershell -ExecutionPolicy Bypass -File .\install.ps1
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

function Test-Tool($name, $hint) {
    if (Get-Command $name -ErrorAction SilentlyContinue) { Write-Host "  [ok]   $name" -ForegroundColor Green; return $true }
    Write-Host "  [miss] $name - $hint" -ForegroundColor Yellow; return $false
}

Write-Host "Champ Fleet setup`n"
Write-Host "Prerequisites:"
$ok = Test-Tool python "install Python 3.11+ from python.org (tick 'Add to PATH')"
Test-Tool claude "npm install -g @anthropic-ai/claude-code, then run 'claude' once and log in with your Claude subscription" | Out-Null
Test-Tool git "install Git for Windows" | Out-Null
Test-Tool docker "optional: Docker Desktop, for the AWS lab environment" | Out-Null
Test-Tool wsl "optional: WSL Ubuntu, for the Flutter environment (see wsl/setup-flutter.sh)" | Out-Null
if (-not $ok) { throw "Python is required." }

$cfg = Join-Path $root "fleet.json"
if (-not (Test-Path $cfg)) {
    Copy-Item (Join-Path $root "fleet.example.json") $cfg
    Write-Host "`nCreated fleet.json from the example. Edit it now: owner, vault, worktree_root and your projects." -ForegroundColor Cyan
} else {
    Write-Host "`nfleet.json already exists; left unchanged."
}

$py = (Get-Command python).Source
$pyw = Join-Path (Split-Path $py) "pythonw.exe"
if (-not (Test-Path $pyw)) { $pyw = $py }
$lnkPath = Join-Path ([Environment]::GetFolderPath("Desktop")) "Champ Fleet.lnk"
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut($lnkPath)
$lnk.TargetPath = $pyw
$lnk.Arguments = '"' + (Join-Path $root "app\launch.pyw") + '"'
$lnk.WorkingDirectory = $root
$lnk.IconLocation = (Join-Path $root "app\champ-fleet.ico") + ",0"
$lnk.Description = "Champ Fleet desktop app"
$lnk.Save()
Write-Host "Desktop shortcut: $lnkPath"
Write-Host "`nDone. Double-click 'Champ Fleet' on your desktop to open the app."
