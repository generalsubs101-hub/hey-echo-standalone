# One-command setup for Hey Echo standalone (Windows 10/11). No Claude app needed.
#   .\install.ps1              install packages and models, add shortcuts, start Hey Echo, open settings
#   .\install.ps1 -Ollama      also install Ollama and download the local vision model (about 2 GB)
#   .\install.ps1 -Uninstall   stop Hey Echo and remove the shortcuts (your files stay)
param([switch]$Ollama, [switch]$Uninstall)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$startup = [Environment]::GetFolderPath('Startup')
$menu = Join-Path ([Environment]::GetFolderPath('Programs')) 'Hey Echo'

function Stop-HeyEcho {
    Get-CimInstance Win32_Process | Where-Object {
        $_.CommandLine -and ($_.CommandLine -match '-m heyecho' -or $_.CommandLine -match 'run\.pyw') -and $_.CommandLine -notmatch '--settings'
    } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
}

if ($Uninstall) {
    Stop-HeyEcho
    Remove-Item (Join-Path $startup 'Hey Echo.lnk') -ErrorAction SilentlyContinue
    Remove-Item $menu -Recurse -ErrorAction SilentlyContinue
    $desk = [Environment]::GetFolderPath('Desktop')
    Remove-Item (Join-Path $desk 'Hey Echo.lnk'), (Join-Path $desk 'Hey Echo settings.lnk') -ErrorAction SilentlyContinue
    Write-Host 'Stopped Hey Echo and removed its shortcuts.'
    return
}

# 1. Python + packages
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py -or $py -like '*WindowsApps*') { throw 'Python 3.11+ is required (python.org installer, tick "Add to PATH").' }
$pyw = Join-Path (Split-Path $py) 'pythonw.exe'
Write-Host 'Installing Python packages...'
& $py -m pip install --quiet -r (Join-Path $root 'requirements.txt')
if ($LASTEXITCODE) { throw 'pip install failed.' }
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) {
    Write-Host 'ffmpeg not found: installing it (needed for the camera and the Edge voice)...'
    winget install --id Gyan.FFmpeg -e --silent --accept-package-agreements --accept-source-agreements | Out-Null
}

# 2. Models: wake word (40 MB), natural voice (350 MB). Speech-to-text downloads itself on first use.
$models = Join-Path $root 'models'
New-Item -ItemType Directory -Force $models, (Join-Path $models 'kokoro') | Out-Null
if (-not (Test-Path (Join-Path $models 'vosk-model-small-en-us-0.15'))) {
    Write-Host 'Downloading the wake-word model...'
    $zip = Join-Path $env:TEMP 'vosk-model-small-en-us-0.15.zip'
    Invoke-WebRequest 'https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip' -OutFile $zip -UseBasicParsing
    Expand-Archive $zip -DestinationPath $models -Force
    Remove-Item $zip
}
$kokoro = 'https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0'
foreach ($f in 'kokoro-v1.0.onnx', 'voices-v1.0.bin') {
    $dst = Join-Path $models "kokoro\$f"
    if (-not (Test-Path $dst)) { Write-Host "Downloading the voice ($f)..."; Invoke-WebRequest "$kokoro/$f" -OutFile $dst -UseBasicParsing }
}
Write-Host 'Preparing speech-to-text...'
& $py -c "from faster_whisper import WhisperModel; WhisperModel('base.en', device='cpu', compute_type='int8')"

# 3. Optional: Ollama + local vision model
if ($Ollama) {
    if (-not (Get-Command ollama -ErrorAction SilentlyContinue) -and -not (Test-Path "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe")) {
        Write-Host 'Installing Ollama...'
        winget install --id Ollama.Ollama -e --silent --accept-package-agreements --accept-source-agreements | Out-Null
    }
    $ol = (Get-Command ollama -ErrorAction SilentlyContinue).Source
    if (-not $ol) { $ol = "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe" }
    Start-Process "$env:LOCALAPPDATA\Programs\Ollama\ollama app.exe" -ErrorAction SilentlyContinue
    Start-Sleep 5
    Write-Host 'Downloading the local vision model (qwen3-vl:2b-instruct, about 2 GB)...'
    & $ol pull qwen3-vl:2b-instruct
}

# 4. .env for keys
if (-not (Test-Path (Join-Path $root '.env'))) { Copy-Item (Join-Path $root '.env.example') (Join-Path $root '.env') }

# 5. Shortcuts: start at sign-in, plus Start menu entries
$sh = New-Object -ComObject WScript.Shell
New-Item -ItemType Directory -Force $menu | Out-Null
$run = Join-Path $root 'run.pyw'
$icon = Join-Path $root 'assets\heyecho.ico'
$desktop = [Environment]::GetFolderPath('Desktop')
function New-Link($path, $args_, $desc) {
    $l = $sh.CreateShortcut($path); $l.TargetPath = $pyw; $l.Arguments = "`"$run`" $args_".Trim()
    $l.WorkingDirectory = $root; $l.IconLocation = $icon; $l.Description = $desc; $l.Save()
}
New-Link (Join-Path $startup 'Hey Echo.lnk') '' 'Start Hey Echo'
foreach ($dir in $menu, $desktop) {
    New-Link (Join-Path $dir 'Hey Echo.lnk') '' 'Start Hey Echo'
    New-Link (Join-Path $dir 'Hey Echo settings.lnk') '--settings' 'Keys, brain, voice and wake word'
}

# 6. Start
Stop-HeyEcho
Start-Process (Join-Path $startup 'Hey Echo.lnk')
Start-Process (Join-Path $menu 'Hey Echo settings.lnk')
Write-Host ''
Write-Host 'Done. In the settings window: add a key (or pick Ollama), choose a voice, Save.'
Write-Host 'Then say "Hey Echo" or press Ctrl+Alt+C.'
