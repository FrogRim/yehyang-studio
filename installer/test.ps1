[CmdletBinding()]
param([string]$Work = '', [string]$Setup = '')
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
if (-not $Work) { $Work = Join-Path (Split-Path $PSScriptRoot -Parent) ('.work/release-installer/' + [Guid]::NewGuid().ToString('N')) }
$Work = [IO.Path]::GetFullPath($Work)
[void][IO.Directory]::CreateDirectory($Work)
$utf8 = [Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.IO.Compression.FileSystem
Add-Type -AssemblyName System.IO.Compression
if (-not $Setup) { $Setup = Join-Path $PSScriptRoot 'YehyangStudio-Setup.exe' }
$setup = [IO.Path]::GetFullPath($Setup)
$root = Join-Path $Work 'installed'
$assets = Join-Path $Work 'assets'
[void][IO.Directory]::CreateDirectory($assets)
$testLog = Join-Path $Work 'tests.log'
$installLog = Join-Path $Work 'install.log'
function Report([string]$text) {
    [IO.File]::AppendAllText($testLog, $text + [Environment]::NewLine, $utf8)
    Write-Output $text
}
function Hash([string]$path) { (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() }
function Assert([bool]$condition, [string]$name) {
    if (-not $condition) { throw "FAIL  $name" }
    Report "PASS  $name"
}
function Zip([string]$name, [object[]]$entries) {
    $path = Join-Path $assets $name
    $archive = [IO.Compression.ZipFile]::Open($path, [IO.Compression.ZipArchiveMode]::Create)
    try {
        foreach ($pair in $entries) {
            $entry = $archive.CreateEntry($pair[0])
            $stream = $entry.Open()
            try { $bytes = $utf8.GetBytes($pair[1]); $stream.Write($bytes,0,$bytes.Length) } finally { $stream.Dispose() }
        }
    } finally { $archive.Dispose() }
    return $path
}
function Asset([string]$id, [string]$path, [string]$kind, [string]$target = '') {
    $value = @{ id = $id; kind = $kind; url = ('https://example.invalid/' + [IO.Path]::GetFileName($path)); size = (Get-Item -LiteralPath $path).Length; sha256 = (Hash $path) }
    if ($target) { $value.target = $target }
    return $value
}
function Manifest([string]$name, [string]$version, [object[]]$items) {
    $path = Join-Path $Work ($name + '.json')
    $value = @{ schema = 1; version = $version; entry = 'app.exe'; repository = 'FrogRim/yehyang-studio'; assets = $items }
    [IO.File]::WriteAllText($path, ($value | ConvertTo-Json -Depth 10 -Compress), $utf8)
    return $path
}
function Run([string]$manifest, [int]$expected, [string]$name, [string]$installRoot = $root) {
    Start-Setup ('--quiet --no-shortcuts --manifest "' + $manifest + '" --root "' + $installRoot + '" --offline-dir "' + $assets + '"') $expected $name
}
function Check-Update([string]$installRoot, [int]$expected, [string]$name, [string]$manifest = '') {
    $arguments = '--quiet --update --no-shortcuts --root "' + $installRoot + '"'
    if ($manifest) { $arguments += ' --manifest "' + $manifest + '" --offline-dir "' + $assets + '"' }
    Start-Setup $arguments $expected $name
}
function Start-Setup([string]$arguments, [int]$expected, [string]$name) {
    $start = [Diagnostics.ProcessStartInfo]::new()
    $start.FileName = $setup
    $start.Arguments = $arguments + ' --log "' + $installLog + '"'
    $start.UseShellExecute = $false
    $start.CreateNoWindow = $true
    $process = [Diagnostics.Process]::Start($start)
    if (-not $process.WaitForExit(30000)) { $process.Kill(); throw 'Installer test timed out.' }
    $code = $process.ExitCode
    $process.Dispose()
    Assert ($code -eq $expected) ($name + ' (exit ' + $code + ')')
    if ($expected -ne 0) {
        $failure = Get-Content -LiteralPath $installLog -Encoding UTF8 | Where-Object { $_ -match ' FAIL ' } | Select-Object -Last 1
        Report ('EXPECTED FAILURE  ' + $failure)
    }
}
try {
    $core1 = Zip 'core-1.zip' @(@('app.exe','editor version one'), @('church/example.py','print(1)'))
    $core2 = Zip 'core-2.zip' @(@('app.exe','editor version two'), @('church/example.py','print(2)'))
    $model = Join-Path $assets 'model.gguf'
    [IO.File]::WriteAllText($model, 'deterministic model fixture', $utf8)
    $modelAsset = Asset 'qwen' $model 'file' 'vendor/qwen/model.gguf'
    $engineZip = Zip 'engine.zip' @(@('engine/bin/tool.exe','engine fixture'), @('engine/LICENSE','license fixture'), @('engine/unneeded.txt','unused'))
    $engineAsset = Asset 'engine' $engineZip 'zip'
    $engineAsset.files = @{ 'engine/bin/tool.exe' = 'vendor/engine/tool.exe'; 'engine/LICENSE' = 'licenses/engine.txt' }
    $first = Manifest 'first' '0.1.0' @((Asset 'core' $core1 'zip'), $modelAsset, $engineAsset)
    Run $first 0 'Fresh installation'
    $pointer = Join-Path $root 'current.json'
    Assert ((Get-Content -LiteralPath $pointer -Raw | ConvertFrom-Json).version -eq '0.1.0') 'Active version recorded after install'
    Assert ((Hash (Join-Path $root 'versions/0.1.0/vendor/qwen/model.gguf')) -eq (Hash $model)) 'Model bytes preserved'
    Assert (Test-Path -LiteralPath (Join-Path $root 'versions/0.1.0/vendor/engine/tool.exe')) 'Mapped ZIP file extracted'
    Assert (-not (Test-Path -LiteralPath (Join-Path $root 'versions/0.1.0/engine/unneeded.txt'))) 'Unmapped ZIP file excluded'
    Run $first 0 'Reinstall checks an identical version'
    Assert ((Get-Content -LiteralPath $installLog -Raw).Contains('VERSION_REUSED 0.1.0')) 'Identical version reused'
    $cache = Join-Path $root ('cache/' + (Hash $model))
    $cacheTime = (Get-Item -LiteralPath $cache).LastWriteTimeUtc
    $second = Manifest 'second' '0.2.0' @((Asset 'core' $core2 'zip'), $modelAsset, $engineAsset)
    Run $second 0 'Update installs a new version'
    Assert ((Get-Content -LiteralPath $pointer -Raw | ConvertFrom-Json).version -eq '0.2.0') 'Update becomes active after staging'
    Assert (Test-Path -LiteralPath (Join-Path $root 'versions/0.1.0/app.exe')) 'Previous editor retained'
    Assert ((Get-Item -LiteralPath $cache).LastWriteTimeUtc -eq $cacheTime) 'Update leaves cached model unchanged'
    Assert ((Get-Content -LiteralPath $installLog -Raw).Contains('CACHE_REUSED qwen')) 'Update uses model cache'
    $savedPointer = [IO.File]::ReadAllText($pointer)
    $bad = Asset 'bad' $model 'file' 'bad.gguf'
    $bad.sha256 = '0' * 64
    $third = Manifest 'corrupt' '0.3.0' @((Asset 'core' $core2 'zip'), $bad)
    Run $third 1 'Reject corrupt model download'
    Assert ([IO.File]::ReadAllText($pointer) -eq $savedPointer) 'Failed update keeps previous active version'
    Assert (-not (Test-Path -LiteralPath (Join-Path $root 'versions/0.3.0'))) 'Failed update does not publish staged version'
    $traversal = Zip 'traversal.zip' @(@('app.exe','safe'), @('../escaped.txt','unsafe'))
    Run (Manifest 'traversal' '0.4.0' @((Asset 'core' $traversal 'zip'))) 1 'Reject ZIP path traversal'
    Assert (-not (Test-Path -LiteralPath (Join-Path $root 'escaped.txt'))) 'ZIP cannot write outside its staged version'
    $duplicate = Zip 'duplicate.zip' @(@('app.exe','one'), @('APP.exe','two'))
    Run (Manifest 'duplicate' '0.4.0' @((Asset 'core' $duplicate 'zip'))) 1 'Reject case-insensitive duplicate paths'
    $badMap = Asset 'engine' $engineZip 'zip'
    $badMap.files = @{ 'engine/bin/tool.exe' = '../outside.exe' }
    Run (Manifest 'bad-map' '0.4.0' @((Asset 'core' $core2 'zip'), $badMap)) 1 'Reject mapped destination traversal'
    $missingMap = Asset 'engine' $engineZip 'zip'
    $missingMap.files = @{ 'engine/missing.exe' = 'tool.exe' }
    Run (Manifest 'missing-map' '0.4.0' @((Asset 'core' $core2 'zip'), $missingMap)) 1 'Reject absent mapped files'
    $http = Asset 'core' $core2 'zip'; $http.url = 'http://example.invalid/core-2.zip'
    Run (Manifest 'http' '0.4.0' @($http)) 1 'Reject HTTP download URLs'
    Run (Manifest 'bad-version' '../0.4.0' @((Asset 'core' $core2 'zip'))) 1 'Reject version path traversal'
    $missingEntry = Zip 'missing-entry.zip' @(@('different.exe','no entry'))
    Run (Manifest 'missing-entry' '0.4.0' @((Asset 'core' $missingEntry 'zip'))) 1 'Reject missing editor entry'
    Run $first 1 'Reject version downgrade'
    $app = Join-Path $root 'versions/0.2.0/app.exe'
    $content = [IO.File]::ReadAllBytes($app)
    [IO.File]::WriteAllText($app, 'modified', $utf8)
    Run $second 1 'Detect modified installed files'
    [IO.File]::WriteAllBytes($app, $content)
    Assert ([IO.File]::ReadAllText($pointer) -eq $savedPointer) 'Every rejected update preserves active version'
    $reused = ([regex]::Matches((Get-Content -LiteralPath $installLog -Raw), 'VERSION_REUSED')).Count
    Check-Update $root 0 'Update check with the installed version succeeds' $second
    $log = Get-Content -LiteralPath $installLog -Raw
    Assert ($log.Contains('UP_TO_DATE 0.2.0')) 'Update check reports the installed version as the newest'
    Assert (([regex]::Matches($log, 'VERSION_REUSED')).Count -eq $reused) 'Update check does not re-read the installed files'
    Check-Update $root 0 'Update check ignores an older published version' $first
    Assert ([IO.File]::ReadAllText($pointer) -eq $savedPointer) 'Update checks without a newer version leave the active version as it was'
    $feed = Join-Path $Work 'feed.json'
    $followed = Join-Path $Work 'followed'
    $followedPointer = Join-Path $followed 'current.json'
    [IO.File]::Copy((Manifest 'feed-5.0.0' '5.0.0' @((Asset 'core' $core1 'zip'), $modelAsset)), $feed)
    Run $feed 0 'Install from a local release list' $followed
    Assert ((Get-Content -LiteralPath $followedPointer -Raw).Contains('feed.json')) 'Installation remembers the release list it came from'
    [IO.File]::Copy((Manifest 'feed-5.0.1' '5.0.1' @((Asset 'core' $core2 'zip'), $modelAsset)), $feed, $true)
    Check-Update $followed 0 'Update check without a list uses the remembered release list'
    Assert ((Get-Content -LiteralPath $followedPointer -Raw | ConvertFrom-Json).version -eq '5.0.1') 'Newer version from the remembered list becomes active'
    [IO.File]::Copy((Manifest 'feed-5.0.2' '5.0.2' @((Asset 'core' $core1 'zip'), $modelAsset)), $feed, $true)
    Check-Update $followed 0 'Second update check still uses the remembered release list'
    Assert ((Get-Content -LiteralPath $followedPointer -Raw | ConvertFrom-Json).version -eq '5.0.2') 'Second automatic update becomes active'
    Check-Update $followed 0 'Update check after the update finds nothing newer'
    Assert ((Get-Content -LiteralPath $installLog -Raw).Contains('UP_TO_DATE 5.0.2')) 'Update check stops at the newest version'
    $large = Join-Path $assets 'large-model.gguf'
    $stream = [IO.File]::Create($large); try { $stream.SetLength(128MB) } finally { $stream.Dispose() }
    [IO.File]::Copy((Manifest 'feed-5.0.3' '5.0.3' @((Asset 'core' $core2 'zip'), $modelAsset, (Asset 'large' $large 'file' 'vendor/large.gguf'))), $feed, $true)
    Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; public static class DiskPriority { [DllImport("ntdll.dll")] static extern int NtQueryInformationProcess(IntPtr p, int k, out int v, int l, out int w); public static int Of(IntPtr process) { int v, w; return NtQueryInformationProcess(process, 33, out v, 4, out w) == 0 ? v : -1; } }'
    $start = [Diagnostics.ProcessStartInfo]::new($setup, ('--quiet --update --no-shortcuts --root "' + $followed + '" --log "' + $installLog + '"'))
    $start.UseShellExecute = $false; $start.CreateNoWindow = $true
    $process = [Diagnostics.Process]::Start($start)
    $clock = [Diagnostics.Stopwatch]::StartNew(); $cpu = @(); $disk = @()
    while (-not $process.HasExited) {
        if ($clock.Elapsed.TotalSeconds -gt 60) { $process.Kill(); throw 'Installer test timed out.' }
        try { $process.Refresh(); $cpu += [string]$process.PriorityClass; $disk += [DiskPriority]::Of($process.Handle) } catch [InvalidOperationException] { }
        Start-Sleep -Milliseconds 20
    }
    Assert ($process.ExitCode -eq 0) 'Background update of a large file succeeds'
    Assert ($cpu -contains 'Idle') ('Background update runs at idle CPU priority (seen: ' + (($cpu | Sort-Object -Unique) -join '/') + ')')
    Assert ($disk -contains 0) ('Background update reads the disk at very low priority (seen: ' + (($disk | Sort-Object -Unique) -join '/') + ')')
    $process.Dispose()
    $assembly = [Reflection.Assembly]::LoadFrom($setup)
    $shortcutMethod = $assembly.GetType('YehyangStudio.Setup.Engine').GetMethod('CreateShortcut', [Reflection.BindingFlags]'Static,NonPublic')
    $link = Join-Path $Work 'Test editor.lnk'
    $directory = Join-Path $root 'versions/0.1.0'
    $shortcutMethod.Invoke($null, @([string](Join-Path $directory 'app.exe'), [string]$directory, [string]$link))
    $shell = New-Object -ComObject WScript.Shell
    try {
        $shortcut = $shell.CreateShortcut($link)
        try { Assert ($shortcut.TargetPath -eq (Join-Path $directory 'app.exe')) 'Windows shortcut points to installed editor' }
        finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($shortcut) }
        $directory = Join-Path $root 'versions/0.2.0'
        $shortcutMethod.Invoke($null, @([string](Join-Path $directory 'app.exe'), [string]$directory, [string]$link))
        $shortcut = $shell.CreateShortcut($link)
        try {
            Assert ($shortcut.TargetPath -eq (Join-Path $directory 'app.exe')) 'Windows shortcut updates to new version'
            Assert ($shortcut.WorkingDirectory -eq $directory) 'Windows shortcut has correct working directory'
        } finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($shortcut) }
    } finally { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($shell) }
    $belongs = $assembly.GetType('YehyangStudio.Setup.Engine').GetMethod('ShortcutPointsInto', [Reflection.BindingFlags]'Static,NonPublic')
    Assert ($belongs.Invoke($null, @([string]$link, [string]$root))) 'Update refreshes a shortcut that opens this installation'
    Assert (-not $belongs.Invoke($null, @([string]$link, [string](Join-Path $Work 'install')))) 'Update leaves a shortcut that opens another installation'
    Assert (-not $belongs.Invoke($null, @([string](Join-Path $Work 'Deleted editor.lnk'), [string]$root))) 'Update does not bring back a deleted shortcut'
    Report 'PASS  All installer integration checks passed.'
    Report ('Logs  ' + $Work)
} catch {
    Report ('FAIL  ' + $_.Exception.ToString())
    throw
}
