[CmdletBinding()]
param(
    [ValidatePattern('^\d+\.\d+\.\d+$')][string]$Version = '0.1.0',
    [string]$ProjectRoot,
    [switch]$ValidateOnly
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$repo = 'FrogRim/yehyang-studio'
$tag = 'v' + $Version
if (-not $ProjectRoot) { $ProjectRoot = Split-Path $PSScriptRoot -Parent }
$ProjectRoot = [IO.Path]::GetFullPath($ProjectRoot)
$releaseDir = Join-Path $ProjectRoot ('dist/releases/' + $tag)
$logDir = Join-Path $ProjectRoot '.work/publication'
[void][IO.Directory]::CreateDirectory($logDir)
$log = Join-Path $logDir ((Get-Date -Format 'yyyyMMdd-HHmmss') + '.log')
$prior = Get-Location
$transcribing = $false
$status = 0
function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    Write-Host ('> ' + $Program + ' ' + ($Arguments -join ' '))
    $null = Get-Command $Program -ErrorAction Stop
    $ErrorActionPreference = 'Continue'
    $output = & $Program @Arguments 2>&1
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        $output | ForEach-Object { Write-Host $_ }
        throw ($Program + ' failed with exit code ' + $code)
    }
    return ($output -join "`n")
}
function Read-OptionalApi([string]$Path) {
    $null = Get-Command gh -ErrorAction Stop
    $ErrorActionPreference = 'Continue'
    $output = & gh api $Path 2>&1
    $code = $LASTEXITCODE
    $body = $output -join "`n"
    if ($code -eq 0) { return ($body | ConvertFrom-Json) }
    if ($body -match 'HTTP 404') { return $null }
    Write-Host $body
    throw ('GitHub request failed with exit code ' + $code + '. No publication was completed.')
}
function Find-Release([string]$Repository, [string]$ReleaseTag) {
    $page = 1
    $tagMatches = @()
    do {
        # Drafts can be absent from /releases/tags/{tag}. The authenticated list includes them.
        $body = Invoke-Checked gh @('api', ('repos/' + $Repository + '/releases?per_page=100&page=' + $page))
        $document = $body | ConvertFrom-Json
        $rows = @($document)
        $tagMatches += @($rows | Where-Object { $_.tag_name -eq $ReleaseTag })
        if ($tagMatches.Count -gt 1) { throw ('Multiple releases use tag ' + $ReleaseTag + '. No release was changed.') }
        $page++
    } while ($rows.Count -eq 100)
    if ($tagMatches.Count -eq 0) { return $null }
    if ([string]$tagMatches[0].id -notmatch '^[1-9][0-9]*$') { throw 'GitHub returned an invalid release ID.' }
    return $tagMatches[0]
}
function Read-Head {
    $ErrorActionPreference = 'Continue'
    $result = & git rev-parse --verify --quiet HEAD 2>&1
    $code = $LASTEXITCODE
    if ($code -eq 0) { return ($result -join "`n").Trim() }
    if ($code -eq 1) { return $null }
    $result | ForEach-Object { Write-Host $_ }
    throw 'Cannot read the local Git repository.'
}
function Test-SourceFiles($State) {
    $approved = @{}
    foreach ($property in $State.sourceFiles.PSObject.Properties) {
        $name = $property.Name
        if ([IO.Path]::IsPathRooted($name) -or $name.Contains('\') -or $name -match '[:"\r\n\x00]' -or ($name.Split('/') | Where-Object { $_ -in @('','.','..','.git') })) {
            throw ('Invalid source path in the verification record: ' + $name)
        }
        if ($property.Value -notmatch '^[0-9a-f]{64}$' -or $approved.ContainsKey($name)) { throw ('Invalid source checksum: ' + $name) }
        $path = Join-Path $ProjectRoot $name
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw ('Missing verified source file: ' + $name) }
        $item = Get-Item -LiteralPath $path
        if (($item.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { throw ('Source links are not supported: ' + $name) }
        if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -ne $property.Value) { throw ('Source changed after verification: ' + $name) }
        $approved[$name] = $property.Value
    }
    if ($approved.Count -eq 0) { throw 'The initial source verification record is empty.' }
    $current = (Invoke-Checked git @('ls-files','--cached','--others','--exclude-standard','-z')).Split([char]0) | Where-Object { $_ }
    if (@($current).Count -ne $approved.Count) { throw 'The visible source file set differs from the verified file set.' }
    foreach ($name in $current) { if (-not $approved.ContainsKey($name)) { throw ('Unverified source file: ' + $name) } }
    return $approved
}
function Test-CommittedFiles($Approved) {
    $tracked = (Invoke-Checked git @('ls-files','-z')).Split([char]0) | Where-Object { $_ }
    if (@($tracked).Count -ne $Approved.Count) { throw 'The initial commit contains an unexpected file set.' }
    foreach ($name in $tracked) {
        if (-not $Approved.ContainsKey($name)) { throw ('Unexpected committed file: ' + $name) }
        $start = New-Object Diagnostics.ProcessStartInfo
        $start.FileName = (Get-Command git -CommandType Application | Select-Object -First 1).Source
        $start.Arguments = 'show "HEAD:' + $name + '"'
        $start.WorkingDirectory = $ProjectRoot
        $start.UseShellExecute = $false
        $start.CreateNoWindow = $true
        $start.RedirectStandardOutput = $true
        $start.RedirectStandardError = $true
        $child = [Diagnostics.Process]::Start($start)
        $algorithm = [Security.Cryptography.SHA256]::Create()
        try {
            $hash = [BitConverter]::ToString($algorithm.ComputeHash($child.StandardOutput.BaseStream)).Replace('-','').ToLowerInvariant()
            $errorText = $child.StandardError.ReadToEnd()
            $child.WaitForExit()
            if ($child.ExitCode -ne 0 -or $hash -ne $Approved[$name]) { throw ('Committed source differs from verification: ' + $name + ' ' + $errorText) }
        } finally { $algorithm.Dispose(); $child.Dispose() }
    }
    Write-Host ('PASS  Initial commit matches all ' + $Approved.Count + ' verified source files.')
}
try {
    Start-Transcript -LiteralPath $log | Out-Null
    $transcribing = $true
    Set-Location -LiteralPath $ProjectRoot
    $stateFile = Join-Path $releaseDir 'publication-state.json'
    if (-not (Test-Path -LiteralPath $stateFile -PathType Leaf)) {
        throw 'The release verification record is missing. Finish the installation, update, lint and editor tests first.'
    }
    $state = Get-Content -LiteralPath $stateFile -Raw -Encoding UTF8 | ConvertFrom-Json
    $head = Read-Head
    $unborn = -not $head
    if (($unborn -and $state.sourceCommit) -or (-not $unborn -and $state.sourceCommit -ne $head) -or $state.version -ne $Version -or $state.status -ne 'passed') {
        throw 'The verification record does not match this source commit and release version.'
    }
    foreach ($required in 'unit','lint','desktopBuild','installerTests','installedEditor') {
        if ($state.checks.$required -ne 'passed') { throw ('A required check has not passed: ' + $required) }
    }
    $approvedSources = $null
    if ($unborn) { $approvedSources = Test-SourceFiles $state }
    elseif ((Invoke-Checked git @('status','--porcelain')).Trim()) { throw 'Commit source changes before publishing.' }
    if ((Invoke-Checked git @('branch','--show-current')).Trim() -ne 'main') { throw 'Publish from the main branch.' }
    $sums = Join-Path $releaseDir 'SHA256SUMS'
    if ($state.sha256Sums -ne (Get-FileHash -LiteralPath $sums -Algorithm SHA256).Hash.ToLowerInvariant()) {
        throw 'The release checksums changed after verification.'
    }
    $assets = New-Object 'System.Collections.Generic.List[string]'
    $hashes = @{}
    foreach ($line in Get-Content -LiteralPath $sums -Encoding UTF8) {
        if (-not $line.Trim()) { continue }
        if ($line -notmatch '^([a-fA-F0-9]{64}) [ *]([^/\\:]+)$') { throw ('Invalid checksum row: ' + $line) }
        $expected = $Matches[1].ToLowerInvariant()
        $name = $Matches[2]
        if ($name -in @('.','..','publication-state.json','SHA256SUMS') -or $hashes.ContainsKey($name)) {
            throw ('Invalid or duplicate release asset: ' + $name)
        }
        $path = Join-Path $releaseDir $name
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw ('Missing release asset: ' + $name) }
        if ((Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant() -ne $expected) {
            throw ('SHA-256 mismatch: ' + $name)
        }
        if ((Get-Item -LiteralPath $path).Length -ge 2GB) { throw ('Release asset exceeds GitHub limit: ' + $name) }
        $hashes[$name] = $expected
        $assets.Add($path)
        Write-Host ('PASS  SHA-256 ' + $name)
    }
    foreach ($required in @(('YehyangStudio-Setup-' + $Version + '.exe'), ('YehyangStudio-Core-' + $Version + '.zip'), 'install-manifest.json')) {
        if (-not $hashes.ContainsKey($required)) { throw ('Missing checksummed asset: ' + $required) }
    }
    $manifest = Get-Content -LiteralPath (Join-Path $releaseDir 'install-manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($manifest.version -ne $Version -or $manifest.repository -ne $repo) { throw 'The installation manifest points to a different version or repository.' }
    $coreName = 'YehyangStudio-Core-' + $Version + '.zip'
    $core = @($manifest.assets | Where-Object { $_.id -eq 'core' })
    $coreUrl = 'https://github.com/' + $repo + '/releases/download/' + $tag + '/' + $coreName
    if ($core.Count -ne 1 -or $core[0].url -ne $coreUrl -or $core[0].sha256 -ne $hashes[$coreName] -or $core[0].size -ne (Get-Item -LiteralPath (Join-Path $releaseDir $coreName)).Length) {
        throw 'The installation manifest does not match the core archive.'
    }
    $assets.Add($sums)
    $notes = Join-Path $ProjectRoot 'release/RELEASE_NOTES.md'
    if (-not (Test-Path -LiteralPath $notes -PathType Leaf)) { throw 'Release notes are missing.' }
    if ($ValidateOnly) {
        $sourceDescription = if ($unborn) { 'verified source snapshot' } else { 'tested commit ' + $head }
        Write-Host ('PASS  Publication inputs match ' + $sourceDescription + '. No GitHub request was made.')
    } else {
        $login = (Invoke-Checked gh @('api','user','--jq','.login')).Trim()
        if ($login -ne 'FrogRim') { throw 'Sign in to GitHub CLI as FrogRim with gh auth login, then run this script again.' }
        if ($unborn) {
            Write-Host (Invoke-Checked git @('config','--local','user.name','FrogRim'))
            Write-Host (Invoke-Checked git @('config','--local','user.email','127326495+FrogRim@users.noreply.github.com'))
            Write-Host (Invoke-Checked git @('config','--local','core.autocrlf','false'))
            $pathspec = Join-Path $logDir 'verified-source-paths.nul'
            [IO.File]::WriteAllText($pathspec, (($approvedSources.Keys | Sort-Object) -join [char]0) + [char]0, [Text.UTF8Encoding]::new($false))
            Write-Host (Invoke-Checked git @('--literal-pathspecs','add',('--pathspec-from-file=' + $pathspec),'--pathspec-file-nul'))
            Write-Host (Invoke-Checked git @('commit','-m','Make Korean local video editing available on Windows'))
            Test-CommittedFiles $approvedSources
            $head = Read-Head
            $state.sourceCommit = $head
            [IO.File]::WriteAllText($stateFile, ($state | ConvertTo-Json -Depth 10), [Text.UTF8Encoding]::new($false))
        }
        $remote = Read-OptionalApi ('repos/' + $repo)
        if ($null -eq $remote) {
            Write-Host (Invoke-Checked gh @('repo','create',$repo,'--public','--description','Korean Windows video editor with local AI','--disable-wiki'))
            $remote = Read-OptionalApi ('repos/' + $repo)
        }
        if ($null -eq $remote -or $remote.private -or $remote.full_name -ne $repo) { throw 'The target must be the public FrogRim/yehyang-studio repository.' }
        $existing = Find-Release $repo $tag
        if ($null -ne $existing -and -not $existing.draft) { throw 'This version is already published. Increase the version instead of replacing it.' }
        $remotes = (Invoke-Checked git @('remote')).Split([char]10)
        if ($remotes -contains 'origin') {
            $origin = (Invoke-Checked git @('remote','get-url','origin')).Trim()
            if ($origin -notin @('https://github.com/FrogRim/yehyang-studio.git','https://github.com/FrogRim/yehyang-studio','git@github.com:FrogRim/yehyang-studio.git')) { throw 'origin points to a different repository.' }
        } else {
            Write-Host (Invoke-Checked git @('remote','add','origin','https://github.com/FrogRim/yehyang-studio.git'))
        }
        Write-Host (Invoke-Checked git @('-c','credential.helper=','-c','credential.helper=!gh auth git-credential','push','--set-upstream','origin','main'))
        $tags = (Invoke-Checked git @('tag','--list',$tag)).Trim()
        if ($tags) {
            if ((Invoke-Checked git @('rev-parse',($tag + '^{commit}'))).Trim() -ne $head) { throw 'The local release tag points to a different commit.' }
        } else {
            Write-Host (Invoke-Checked git @('tag','-a',$tag,'-m',('Make ' + $Version + ' available for Windows installation')))
        }
        Write-Host (Invoke-Checked git @('-c','credential.helper=','-c','credential.helper=!gh auth git-credential','push','origin',('refs/tags/' + $tag)))
        if ($null -eq $existing) {
            Write-Host (Invoke-Checked gh @('release','create',$tag,'--repo',$repo,'--draft','--verify-tag','--title',('Yehyang Studio ' + $Version),'--notes-file',$notes))
            $existing = Find-Release $repo $tag
        }
        if ($null -eq $existing -or -not $existing.draft) { throw 'Cannot find the draft release after creation.' }
        $releaseId = [string]$existing.id
        foreach ($path in $assets) {
            Write-Host (Invoke-Checked gh @('release','upload',$tag,$path,'--repo',$repo,'--clobber'))
        }
        $uploaded = Read-OptionalApi ('repos/' + $repo + '/releases/' + $releaseId)
        if ($null -eq $uploaded -or -not $uploaded.draft -or [string]$uploaded.id -ne $releaseId -or $uploaded.tag_name -ne $tag) { throw 'Cannot verify the uploaded draft release.' }
        foreach ($path in $assets) {
            $file = Get-Item -LiteralPath $path
            $found = @($uploaded.assets | Where-Object { $_.name -eq $file.Name })
            $expected = 'sha256:' + (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($found.Count -ne 1 -or $found[0].size -ne $file.Length -or $found[0].digest -ne $expected) {
                throw ('Uploaded asset verification failed: ' + $file.Name + '. The release remains a draft.')
            }
        }
        Write-Host (Invoke-Checked gh @('release','edit',$tag,'--repo',$repo,'--draft=false','--latest','--verify-tag','--notes-file',$notes))
        Write-Host ('PASS  Published https://github.com/' + $repo + '/releases/tag/' + $tag)
    }
} catch {
    Write-Host ('FAILED  ' + $_.Exception.Message) -ForegroundColor Red
    Write-Host $_.ScriptStackTrace
    $status = 1
} finally {
    Set-Location -LiteralPath $prior.Path
    if ($transcribing) { Stop-Transcript | Out-Null }
}
exit $status
