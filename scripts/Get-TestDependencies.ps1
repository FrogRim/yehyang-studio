[CmdletBinding()]
param(
    [string]$ProjectRoot,
    [string]$CacheDirectory
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
if (-not $ProjectRoot) { $ProjectRoot = Split-Path $PSScriptRoot -Parent }
$ProjectRoot = [IO.Path]::GetFullPath($ProjectRoot)
if (-not $CacheDirectory) { $CacheDirectory = Join-Path $ProjectRoot '.work/test-dependencies' }
$CacheDirectory = [IO.Path]::GetFullPath($CacheDirectory)
[void][IO.Directory]::CreateDirectory($CacheDirectory)
Add-Type -AssemblyName System.IO.Compression.FileSystem
function Get-Archive([string]$Name, [string]$Url, [string]$Hash) {
    $path = Join-Path $CacheDirectory $Name
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        $temporary = $path + '.download'
        Invoke-WebRequest -Uri $Url -OutFile $temporary -UseBasicParsing
        if ((Get-FileHash -LiteralPath $temporary -Algorithm SHA256).Hash.ToLowerInvariant() -ne $Hash) { throw ('Downloaded archive hash mismatch: ' + $Name) }
        [IO.File]::Move($temporary, $path)
    }
    if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -ne $Hash) { throw ('Archive hash mismatch: ' + $Name) }
    return $path
}
function Copy-Entry([IO.Compression.ZipArchive]$Archive, [string]$Entry, [string]$Target, [string]$Hash) {
    $targetPath = Join-Path $ProjectRoot $Target
    if (Test-Path -LiteralPath $targetPath -PathType Leaf) {
        if ((Get-FileHash -LiteralPath $targetPath -Algorithm SHA256).Hash.ToLowerInvariant() -ne $Hash) { throw ('Existing tool differs. Kept it unchanged: ' + $Target) }
        Write-Host ('PASS  Existing verified tool ' + $Target)
        return
    }
    $source = $Archive.GetEntry($Entry)
    if ($null -eq $source) { throw ('Missing archive entry: ' + $Entry) }
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($targetPath))
    [IO.Compression.ZipFileExtensions]::ExtractToFile($source, $targetPath, $false)
    if ((Get-FileHash -LiteralPath $targetPath -Algorithm SHA256).Hash.ToLowerInvariant() -ne $Hash) { throw ('Extracted tool hash mismatch: ' + $Target) }
    Write-Host ('PASS  Installed verified test tool ' + $Target)
}
$ffmpeg = Get-Archive 'ffmpeg-8.1.1-full_build.zip' 'https://github.com/GyanD/codexffmpeg/releases/download/8.1.1/ffmpeg-8.1.1-full_build.zip' '49b28c5f16addd40239a66949973458769b7056fb7752c30ac0d53389d09a552'
$archive = [IO.Compression.ZipFile]::OpenRead($ffmpeg)
try {
    Copy-Entry $archive 'ffmpeg-8.1.1-full_build/bin/ffmpeg.exe' 'vendor/ffmpeg/ffmpeg.exe' '09948d4cdd0650da6ff5a87577469f2a218dc2615ae379f8f734d24c49de0f73'
    Copy-Entry $archive 'ffmpeg-8.1.1-full_build/bin/ffprobe.exe' 'vendor/ffmpeg/ffprobe.exe' 'a6618e99bb58869ded3c6f37b53aa1a8d701c3591dbb7b5b317d47369c112be2'
} finally { $archive.Dispose() }
$filmcraft = Get-Archive 'filmcraft-0.21.0-windows-x64-portable.zip' 'https://github.com/storytold/filmcraft/releases/download/v0.21.0/filmcraft-0.21.0-windows-x64-portable.zip' '59aa7c7f8e4ad2bb14ce58622b4d22d7ed0142172c5597a6a3f81f6eb20862da'
$archive = [IO.Compression.ZipFile]::OpenRead($filmcraft)
try {
    Copy-Entry $archive 'filmcraft-0.21.0-windows-x64-portable/filmcraft-cli.exe' 'vendor/filmcraft/filmcraft-cli.exe' '81153ca9bd75829863222f1212ea66b8a267d1933eaf479b04c7789d1ea346fa'
} finally { $archive.Dispose() }
$webview = Get-Archive 'microsoft.web.webview2.1.0.4370.26.nupkg' 'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4370.26/microsoft.web.webview2.1.0.4370.26.nupkg' '1c0dacac84b70109b3fd42f90c53a0ba942abc3a87590d7a4e0ccd86e4a06cf4'
$archive = [IO.Compression.ZipFile]::OpenRead($webview)
try {
    Copy-Entry $archive 'lib/net462/Microsoft.Web.WebView2.Core.dll' 'vendor/webview2/Microsoft.Web.WebView2.Core.dll' '43319abb99f77a74cc7e05c987e8e3dc9029bfd95bb2bbb9eef61c4976998313'
    Copy-Entry $archive 'lib/net462/Microsoft.Web.WebView2.Wpf.dll' 'vendor/webview2/Microsoft.Web.WebView2.Wpf.dll' 'bacbc2252b260d20329b8bedc09390e61df21b7e8aef3fc1411862d86ddbae03'
    Copy-Entry $archive 'runtimes/win-x64/native/WebView2Loader.dll' 'vendor/webview2/WebView2Loader.dll' '37996d81f0f3a13e93549f74f722fce25d70b00e93e4a470c34b75d7231bfd1d'
} finally { $archive.Dispose() }
Write-Host 'PASS  FFmpeg, FilmCraft and WebView2 build and test dependencies are ready.'
