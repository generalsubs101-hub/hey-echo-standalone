# cam.ps1 - let Claude see the physical world through a camera.
#   .\cam.ps1                          laptop webcam snapshot  -> cam\cam.jpg
#   .\cam.ps1 -Clip 6                  laptop 6s video         -> cam\cam.mp4 + cam\sheet.jpg (frame grid)
#   .\cam.ps1 -Source android          phone camera over adb (USB or wireless), back lens
#   .\cam.ps1 -Source android -Facing front -Clip 5
#   .\cam.ps1 -Source url -Url http://192.168.1.20:8080   (IP Webcam app, Wi-Fi, no adb)
param(
  [ValidateSet('laptop','android','url')][string]$Source = 'laptop',
  [int]$Clip = 0,
  [ValidateSet('back','front')][string]$Facing = 'back',
  [string]$Serial,
  [string]$Url
)
$ErrorActionPreference = 'Continue'   # native tools write progress to stderr; failures checked via exit codes / files
$dir = Join-Path $PSScriptRoot 'cam'
New-Item -ItemType Directory -Force $dir | Out-Null
$jpg = Join-Path $dir 'cam.jpg'; $mp4 = Join-Path $dir 'cam.mp4'; $sheet = Join-Path $dir 'sheet.jpg'
Remove-Item $jpg,$mp4,$sheet -ErrorAction SilentlyContinue

function Invoke-Ff { $o = & ffmpeg -hide_banner -loglevel error -y @args 2>&1; if ($LASTEXITCODE) { throw "ffmpeg failed ($LASTEXITCODE): $o" } }
function Get-LastFrame { Invoke-Ff -sseof -0.4 -i $mp4 -update 1 '-q:v' 2 $jpg }
function New-Sheet([int]$secs) {
  $n = [math]::Min([math]::Max($secs,1), 9); $fps = $n / [double]$secs
  $cols = [math]::Ceiling([math]::Sqrt($n)); $rows = [math]::Ceiling($n / $cols)
  Invoke-Ff -i $mp4 -vf ("fps={0},scale=640:-2,tile={1}x{2}" -f $fps.ToString([cultureinfo]::InvariantCulture),$cols,$rows) '-frames:v' 1 '-q:v' 3 $sheet
}

switch ($Source) {
  'laptop' {
    $list = & ffmpeg -hide_banner -list_devices true -f dshow -i dummy 2>&1 | Out-String
    $m = [regex]::Match($list, '"([^"]+)"\s*\(video\)')
    $name = if ($m.Success) { $m.Groups[1].Value } else { 'HP True Vision HD Camera' }
    if ($Clip -gt 0) {
      Invoke-Ff -f dshow -i "video=$name" -t $Clip '-c:v' libx264 -preset ultrafast -pix_fmt yuv420p $mp4
      Get-LastFrame; New-Sheet $Clip
    } else {
      # 1.5s warm-up so exposure/focus settle; keep the last frame
      Invoke-Ff -f dshow -i "video=$name" -t 1.5 -update 1 '-q:v' 2 $jpg
    }
  }
  'android' {
    $secs = [math]::Max($Clip, 2)
    $a = @('--video-source=camera', "--camera-facing=$Facing", '--no-audio', '--no-playback', '--no-window',
           "--record=$mp4", "--time-limit=$secs")
    if ($Serial) { $a = @('-s', $Serial) + $a }
    & scrcpy @a 2>&1 | Out-Null
    if (-not (Test-Path $mp4)) { throw "No video from phone. Check: adb devices (authorized?), Android 12+ for camera source." }
    Get-LastFrame; if ($Clip -gt 0) { New-Sheet $Clip }
  }
  'url' {
    if (-not $Url) { throw 'Give -Url, e.g. http://192.168.1.20:8080 (IP Webcam app)' }
    $base = $Url.TrimEnd('/')
    if ($Clip -gt 0) {
      $fd = Join-Path $dir 'frames'; Remove-Item $fd -Recurse -ErrorAction SilentlyContinue; New-Item -ItemType Directory $fd | Out-Null
      for ($i = 1; $i -le [math]::Min($Clip,9); $i++) { Invoke-WebRequest "$base/shot.jpg" -OutFile (Join-Path $fd ('f{0:d2}.jpg' -f $i)) -UseBasicParsing; Start-Sleep -Milliseconds 900 }
      Copy-Item (Get-ChildItem $fd | Select-Object -Last 1).FullName $jpg
      Invoke-Ff -framerate 1 -i (Join-Path $fd 'f%02d.jpg') -vf 'scale=640:-2,tile=3x3' '-frames:v' 1 '-q:v' 3 $sheet
    } else { Invoke-WebRequest "$base/shot.jpg" -OutFile $jpg -UseBasicParsing }
  }
}

"source=$Source" + $(if ($Source -eq 'android') { " facing=$Facing" })
if (Test-Path $jpg)   { "snapshot=$jpg" }
if (Test-Path $sheet) { "sheet=$sheet" }
if (Test-Path $mp4)   { "video=$mp4" }

