# Installs dq-pipeline on Windows with one line, no Python needed beforehand. Paste into PowerShell:
#   powershell -ExecutionPolicy ByPass -c "irm https://raw.githubusercontent.com/Behindokht/dq-pipeline/main/install/windows.ps1 | iex"
# What it does, and nothing else:
#   1. installs uv (https://docs.astral.sh/uv/), a small program that installs Python tools,
#      if it is not there yet; uv puts its own copy of Python in your user folder
#   2. installs dq-pipeline with the browser interface (from PyPI) into your user folder
#   3. puts "Data Quality Check" on your Desktop: double-click it to start
#   4. lets you also type dqp in a new PowerShell window (uv adds its folder to your PATH)
#   5. starts it once, so you can try it now
# No administrator rights, nothing outside your user folder. To remove everything:
#   uv tool uninstall dq-pipeline   and delete "Data Quality Check" from your Desktop
$ErrorActionPreference = "Stop"

$Spec = if ($env:DQP_INSTALL_SPEC) { $env:DQP_INSTALL_SPEC } else { "dq-pipeline[gui]" }
function Say($text) { Write-Host "`n==> $text" -ForegroundColor Cyan }

$Uv = (Get-Command uv -ErrorAction SilentlyContinue).Source
if (-not $Uv) { $Uv = Join-Path $HOME ".local\bin\uv.exe" }
if (-not (Test-Path $Uv)) {
    Say "Installing uv (installs Python tools; about 30 seconds)"
    powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
    if ($LASTEXITCODE -ne 0) { throw "uv could not be installed" }
}

Say "Installing dq-pipeline (a minute or two the first time)"
& $Uv tool install --python 3.12 --force $Spec
if ($LASTEXITCODE -ne 0) { throw "dq-pipeline could not be installed" }
$Bin = (& $Uv tool dir --bin).Trim()
$Dqp = Join-Path $Bin "dqp.exe"
& $Dqp --version
# uv reports on stderr even when all is well, which Windows PowerShell would treat as an error here
$ErrorActionPreference = "Continue"
& $Uv tool update-shell 2>&1 | Out-Null
$ErrorActionPreference = "Stop"

$Desktop = [Environment]::GetFolderPath("Desktop")
if ($Desktop -and (Test-Path $Desktop)) {
    $Link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $Desktop "Data Quality Check.lnk"))
    $Link.TargetPath = $Dqp
    $Link.Arguments = "gui"
    $Link.WorkingDirectory = $HOME
    $Link.Description = "Starts dq-pipeline in your browser. Close its window to stop it."
    $Link.Save()
    Say "Added ""Data Quality Check"" to your Desktop: double-click it to start next time."
} else {
    Say "To start next time, type:  & ""$Dqp"" gui"
}

if ($env:DQP_NO_START -eq "1") { return }
Say "Starting: your browser opens in a few seconds. Close this window to stop."
& $Dqp gui
