param(
    [ValidateSet('Start', 'Stop', 'Status')]
    [string]$Action = 'Start',
    [switch]$SetupOnly,
    [switch]$Background,
    [switch]$LocalOnly
)

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
# LocalOnly is retained for compatibility; this launcher never accesses a cloud account.
$pidFile = Join-Path $PSScriptRoot 'data/local-bot.pid'
$processFile = Join-Path $PSScriptRoot 'data/local-bot-process.json'
$expectedPython = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot '.venv/Scripts/python.exe'))
$existingBot = $null

if (-not $SetupOnly -and (Test-Path -LiteralPath './data/local-bot.pid')) {
    $recordedBotPid = 0
    if ([int]::TryParse((Get-Content -LiteralPath './data/local-bot.pid' -Raw).Trim(), [ref]$recordedBotPid)) {
        $existingBot = Get-Process -Id $recordedBotPid -ErrorAction SilentlyContinue
        if ($existingBot -and $existingBot.Path -ne $expectedPython) { $existingBot = $null }
        if ($existingBot -and (Test-Path -LiteralPath $processFile)) {
            $savedProcess = Get-Content -LiteralPath $processFile -Raw | ConvertFrom-Json
            if ($savedProcess.StartTimeUtc -ne $existingBot.StartTime.ToUniversalTime().ToString('o')) {
                $existingBot = $null
            }
        }
    }
}

if ($Action -eq 'Status') {
    if ($existingBot) { Write-Host "Bitcord is running locally (PID $($existingBot.Id))." }
    else { Write-Host 'Bitcord is not running through this launcher.' }
    return
}
if ($Action -eq 'Stop') {
    if (-not $existingBot) { Write-Host 'No matching local Bitcord process is running.'; return }
    # Windows venv Python starts a child interpreter; stop its whole verified tree,
    # including any active FFmpeg/yt-dlp subprocesses, to avoid orphaned playback.
    & taskkill /PID $existingBot.Id /T /F
    if ($LASTEXITCODE -ne 0) { throw 'Could not stop Bitcord.' }
    Remove-Item -LiteralPath $pidFile -ErrorAction SilentlyContinue
    Remove-Item -LiteralPath $processFile -ErrorAction SilentlyContinue
    Write-Host 'Bitcord stopped.'
    return
}
if ($existingBot) { Write-Host "Bitcord is already running locally (PID $($existingBot.Id))."; return }

function Refresh-ToolPath {
    $env:Path = $env:Path + ';' + [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
        [Environment]::GetEnvironmentVariable('Path', 'User')
}

function Install-Tool([string]$PackageId) {
    if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
        throw 'Install App Installer from Microsoft Store, then run this script again.'
    }
    & winget install --id $PackageId --exact --accept-source-agreements --accept-package-agreements --disable-interactivity
    if ($LASTEXITCODE -ne 0) { throw "Installation failed for $PackageId." }
    Refresh-ToolPath
}

Refresh-ToolPath

# Use a real Python installation, never the Microsoft Store execution alias.
$pythonExe = Join-Path $env:LOCALAPPDATA 'Programs/Python/Python312/python.exe'
if (-not (Test-Path -LiteralPath $pythonExe)) {
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if ($pythonCommand -and $pythonCommand.Source -notlike '*WindowsApps*') {
        $pythonExe = $pythonCommand.Source
    } else {
        Install-Tool 'Python.Python.3.12'
    }
}
if (-not (Test-Path -LiteralPath $pythonExe)) {
    throw 'Python 3.12 was not found. Install Python 3.12 for your user and run again.'
}
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { Install-Tool 'Gyan.FFmpeg' }
if (-not (Get-Command deno -ErrorAction SilentlyContinue)) { Install-Tool 'DenoLand.Deno' }
foreach ($tool in @('ffmpeg', 'deno')) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        throw "$tool is not on PATH. Open a new PowerShell window and run again."
    }
}

$venvPython = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $venvPython)) {
    & $pythonExe -m venv (Join-Path $PSScriptRoot '.venv')
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python environment.' }
}
$requirementsHash = (Get-FileHash -LiteralPath './requirements.txt' -Algorithm SHA256).Hash
$installStamp = Join-Path $PSScriptRoot '.venv/bitcord-requirements.sha256'
if (-not (Test-Path -LiteralPath $installStamp) -or
    (Get-Content -LiteralPath $installStamp -Raw).Trim() -ne $requirementsHash) {
    & $venvPython -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Python dependency installation failed.' }
    Set-Content -LiteralPath $installStamp -Value $requirementsHash
}

$tokenFile = Join-Path $PSScriptRoot 'discord-token.txt'
if (-not (Test-Path -LiteralPath $tokenFile)) { throw 'Save the Discord bot token in discord-token.txt first. Do not paste it into chat.' }
if (-not (Test-Path -LiteralPath './config.txt')) {
    Copy-Item -LiteralPath './config.example.txt' -Destination './config.txt'
}
$environmentKeys = @('DISCORD_BOT_TOKEN', 'PLAYLISTS_DIRECTORY', 'DATA_DIRECTORY', 'LOG_FILE', 'LOG_TO_FILE', 'PYTHONUTF8')
$previousEnvironment = @{}
foreach ($key in $environmentKeys) { $previousEnvironment[$key] = [Environment]::GetEnvironmentVariable($key, 'Process') }
try {
    $env:DISCORD_BOT_TOKEN = (Get-Content -LiteralPath $tokenFile -Raw).Trim()
    if (-not $env:DISCORD_BOT_TOKEN) { throw 'discord-token.txt is empty.' }
    $env:PLAYLISTS_DIRECTORY = Join-Path $PSScriptRoot 'playlists'
    $env:DATA_DIRECTORY = Join-Path $PSScriptRoot 'data'
    $env:LOG_FILE = Join-Path $PSScriptRoot 'logs/bot.log'
    $env:LOG_TO_FILE = 'true'
    $env:PYTHONUTF8 = '1'
    foreach ($folder in @('playlists/diagnostics', 'data', 'logs')) {
        New-Item -ItemType Directory -Path $folder -Force | Out-Null
    }
    # Cookies are optional. Existing working cookies are never overwritten.
    $cookieExport = Get-Item -LiteralPath './youtube-cookies.txt' -ErrorAction SilentlyContinue
    $cookieDestination = Join-Path $PSScriptRoot 'data/cookies.txt'
    if ($cookieExport -and -not (Test-Path -LiteralPath $cookieDestination)) {
        Copy-Item -LiteralPath $cookieExport.FullName -Destination $cookieDestination
    }
    & $venvPython deploy/create_voice_test.py --output playlists/diagnostics/voice-test.wav
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the voice test audio.' }
    & $venvPython deploy/verify.py
    if ($LASTEXITCODE -ne 0) { throw 'Local bot checks failed.' }
    & $venvPython main.py --check-config
    if ($LASTEXITCODE -ne 0) { throw 'Local configuration check failed.' }
    if ($SetupOnly) {
        Write-Host 'Local setup passed. The bot has not been started.'
        return
    }

    if ($Background) {
        $botProcess = Start-Process -FilePath $venvPython -ArgumentList 'main.py' -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $PSScriptRoot 'logs/local-stdout.log') -RedirectStandardError (Join-Path $PSScriptRoot 'logs/local-stderr.log') -PassThru
        Set-Content -LiteralPath (Join-Path $PSScriptRoot 'data/local-bot.pid') -Value $botProcess.Id
        @{ Pid = $botProcess.Id; StartTimeUtc = $botProcess.StartTime.ToUniversalTime().ToString('o') } |
            ConvertTo-Json | Set-Content -LiteralPath $processFile
        Start-Sleep -Milliseconds 1000
        $botProcess.Refresh()
        if ($botProcess.HasExited) { throw 'Bitcord exited during startup. Check logs/local-stderr.log.' }
        Write-Host "Started Bitcord in the background (PID $($botProcess.Id)). Check logs/bot.log for connection status."
        return
    }
    Write-Host 'Starting Bitcord locally. Keep this window open. Press Ctrl+C to stop.'
    & $venvPython main.py
    if ($LASTEXITCODE -ne 0) { throw 'Bitcord exited with an error. See logs/bot.log.' }
} finally {
    foreach ($key in $environmentKeys) { [Environment]::SetEnvironmentVariable($key, $previousEnvironment[$key], 'Process') }
}
