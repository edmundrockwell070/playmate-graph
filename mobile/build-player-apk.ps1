param(
    [Parameter(Mandatory=$true)][ValidatePattern('^https?://')][string]$ServerUrl,
    [ValidateSet('debug','release')][string]$BuildType = 'debug'
)
$ErrorActionPreference = 'Stop'
$mobileRoot = (Resolve-Path (Join-Path $PSScriptRoot '.')).Path
$androidRoot = Join-Path $mobileRoot 'android'
$env:PLAYMATE_MOBILE_SERVER_URL = $ServerUrl.TrimEnd('/')
$env:JAVA_HOME = if ($env:JAVA_HOME) { $env:JAVA_HOME } else { 'C:\Program Files\Android\Android Studio\jbr' }
$env:ANDROID_HOME = if ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { Join-Path $env:LOCALAPPDATA 'Android\Sdk' }
if ($ServerUrl -notmatch '^https://') { Write-Warning '当前服务器使用 HTTP；正式公开分发建议改用 HTTPS。' }
if (!(Test-Path (Join-Path $env:JAVA_HOME 'bin\java.exe'))) { throw "找不到 JDK：$env:JAVA_HOME" }
if (!(Test-Path (Join-Path $env:ANDROID_HOME 'platforms'))) { throw "找不到 Android SDK：$env:ANDROID_HOME" }
Push-Location $mobileRoot
try { npx cap sync android; if ($LASTEXITCODE -ne 0) { throw "Capacitor 同步失败，exit=$LASTEXITCODE" } } finally { Pop-Location }
$task = if ($BuildType -eq 'release') { 'assembleRelease' } else { 'assembleDebug' }
Push-Location $androidRoot
try { & (Join-Path $androidRoot 'gradlew.bat') $task --no-daemon; if ($LASTEXITCODE -ne 0) { throw "Android 构建失败，exit=$LASTEXITCODE" } } finally { Pop-Location }
$variant = if ($BuildType -eq 'release') { 'release' } else { 'debug' }
Write-Host "APK 已生成：$(Join-Path $androidRoot "app\build\outputs\apk\$variant\app-$variant.apk")"
