[CmdletBinding()]
param([string]$Work)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
if (-not $Work) { $Work = Join-Path (Split-Path $PSScriptRoot -Parent) '.work/publication-tests' }
$root = Join-Path ([IO.Path]::GetFullPath($Work)) ([Guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($root)
$release = Join-Path $root 'dist/releases/v0.1.0'
[void][IO.Directory]::CreateDirectory($release)
[void][IO.Directory]::CreateDirectory((Join-Path $root 'release'))
$utf8 = [Text.UTF8Encoding]::new($false)
function Write-Text([string]$Path, [string]$Text) { [IO.File]::WriteAllText($Path, $Text, $utf8) }
Write-Text (Join-Path $root '.gitignore') "/dist/`n/.work/`n"
Write-Text (Join-Path $root 'release/RELEASE_NOTES.md') 'Test release notes.'
$prior = Get-Location
try {
    Set-Location -LiteralPath $root
    & git init -b main
    if ($LASTEXITCODE -ne 0) { throw 'git init failed.' }
    & git add .gitignore release/RELEASE_NOTES.md
    if ($LASTEXITCODE -ne 0) { throw 'git add failed.' }
    & git -c user.name='Publication Test' -c user.email='test@example.invalid' commit -m 'Keep publication validation reproducible'
    if ($LASTEXITCODE -ne 0) { throw 'git commit failed.' }
    $head = (& git rev-parse HEAD).Trim()
    $checks = @{ unit='passed'; lint='passed'; desktopBuild='passed'; installerTests='passed'; installedEditor='passed' }
    $state = @{ sourceCommit=$head; version='0.1.0'; status='passed'; checks=$checks }
    $stateFile = Join-Path $release 'publication-state.json'
    Write-Text $stateFile ($state | ConvertTo-Json -Depth 5)
    $names = @('YehyangStudio-Setup-0.1.0.exe', 'YehyangStudio-Core-0.1.0.zip', 'install-manifest.json')
    Write-Text (Join-Path $release $names[0]) 'synthetic executable payload'
    Write-Text (Join-Path $release $names[1]) 'synthetic core payload'
    $core = @{ id='core'; url='https://github.com/FrogRim/yehyang-studio/releases/download/v0.1.0/YehyangStudio-Core-0.1.0.zip'; sha256=(Get-FileHash -LiteralPath (Join-Path $release $names[1]) -Algorithm SHA256).Hash.ToLowerInvariant(); size=(Get-Item -LiteralPath (Join-Path $release $names[1])).Length }
    Write-Text (Join-Path $release $names[2]) (@{version='0.1.0'; repository='FrogRim/yehyang-studio'; assets=@($core)} | ConvertTo-Json -Depth 5)
    $rows = foreach ($name in $names) { (Get-FileHash -LiteralPath (Join-Path $release $name) -Algorithm SHA256).Hash.ToLowerInvariant() + '  ' + $name }
    Write-Text (Join-Path $release 'SHA256SUMS') ($rows -join "`n")
    $state.sha256Sums = (Get-FileHash -LiteralPath (Join-Path $release 'SHA256SUMS') -Algorithm SHA256).Hash.ToLowerInvariant()
    Write-Text $stateFile ($state | ConvertTo-Json -Depth 5)
    function Run-Case([string]$Name, [int]$ExpectedCode, [string]$Text) {
        $output = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'Publish-GitHub.ps1') -ProjectRoot $root -ValidateOnly 2>&1
        $code = $LASTEXITCODE
        $body = $output -join "`n"
        Write-Text (Join-Path $root ('.work/' + $Name + '.log')) $body
        if ($code -ne $ExpectedCode -or -not $body.Contains($Text)) {
            Write-Host $body
            throw ('FAIL ' + $Name + ': exit ' + $code + ', expected ' + $ExpectedCode)
        }
        Write-Host ('PASS  ' + $Name)
    }
    Run-Case 'valid-test-record-and-assets' 0 'No GitHub request was made.'
    Write-Text (Join-Path $release $names[0]) 'corrupted executable payload'
    Run-Case 'reject-changed-installer' 1 'SHA-256 mismatch'
    Write-Text (Join-Path $release $names[0]) 'synthetic executable payload'
    $state.sourceCommit = '0000000000000000000000000000000000000000'
    Write-Text $stateFile ($state | ConvertTo-Json -Depth 5)
    Run-Case 'reject-different-source-commit' 1 'does not match this source commit'
    $state.sourceCommit = $head
    $checks.installedEditor = 'pending'
    Write-Text $stateFile ($state | ConvertTo-Json -Depth 5)
    Run-Case 'reject-incomplete-editor-test' 1 'A required check has not passed'
    $checks.installedEditor = 'passed'
    Write-Text $stateFile ($state | ConvertTo-Json -Depth 5)
    Write-Text (Join-Path $release 'SHA256SUMS') (($rows -join "`n") + "`n")
    Run-Case 'reject-rebuilt-release-checksums' 1 'The release checksums changed after verification.'
    Write-Text (Join-Path $release 'SHA256SUMS') ($rows -join "`n")
    Write-Text (Join-Path $root 'release/RELEASE_NOTES.md') 'Changed after testing.'
    Run-Case 'reject-uncommitted-source' 1 'Commit source changes before publishing.'
    $firstRoot = $root
    $root = Join-Path ([IO.Path]::GetFullPath($Work)) ([Guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($root)
    [void][IO.Directory]::CreateDirectory((Join-Path $root 'release'))
    $release = Join-Path $root 'dist/releases/v0.1.0'
    [void][IO.Directory]::CreateDirectory($release)
    Write-Text (Join-Path $root '.gitignore') "/dist/`n/.work/`n"
    Write-Text (Join-Path $root 'release/RELEASE_NOTES.md') 'First verified release.'
    Write-Text (Join-Path $root 'release/사용안내.txt') '예향Studio의 한국어 설치 안내입니다.'
    foreach ($name in $names + 'SHA256SUMS') { Copy-Item -LiteralPath (Join-Path $firstRoot ('dist/releases/v0.1.0/' + $name)) -Destination (Join-Path $release $name) }
    & git -C $root init -b main
    if ($LASTEXITCODE -ne 0) { throw 'Unborn fixture git init failed.' }
    $state.sourceCommit = $null
    $state.sourceFiles = @{}
    foreach ($name in '.gitignore','release/RELEASE_NOTES.md','release/사용안내.txt') { $state.sourceFiles[$name] = (Get-FileHash -LiteralPath (Join-Path $root $name) -Algorithm SHA256).Hash.ToLowerInvariant() }
    $stateFile = Join-Path $release 'publication-state.json'
    Write-Text $stateFile ($state | ConvertTo-Json -Depth 5)
    Run-Case 'validate-unborn-main-without-git-writes' 0 'No GitHub request was made.'
    Write-Text (Join-Path $root 'unreviewed.txt') 'Do not publish me.'
    Run-Case 'reject-extra-unreviewed-source' 1 'visible source file set differs'
    [IO.File]::Delete((Join-Path $root 'unreviewed.txt'))
    Write-Text (Join-Path $root 'release/RELEASE_NOTES.md') 'Edited after verification.'
    Run-Case 'reject-changed-unborn-source' 1 'Source changed after verification'
    Write-Text (Join-Path $root 'release/RELEASE_NOTES.md') 'First verified release.'
    $driver = Join-Path $root '.work/mock-publication.ps1'
    Write-Text $driver @'
param([string]$Publisher, [string]$Root, [switch]$Published, [switch]$ExistingDraft)
$ErrorActionPreference = 'Stop'
$global:realGit = (Get-Command git -CommandType Application | Select-Object -First 1).Source
$global:mockRoot = $Root
$global:mockPublished = [bool]$Published
$global:mockState = @{ draftCreated=[bool]$ExistingDraft; published=$false; pushes=0; assets=@(); createCalls=0; listPages=@(); detailReads=0; tagLookups=0 }
function Save-MockState {
    [IO.File]::WriteAllText((Join-Path $global:mockRoot '.work/mock-state.json'), ($global:mockState | ConvertTo-Json -Depth 5))
}
function global:git {
    if ($args -contains 'push') { $global:mockState.pushes++; $global:LASTEXITCODE=0; return 'MOCK git push (no network)' }
    & $global:realGit @args
}
function global:gh {
    $global:LASTEXITCODE=0
    if ($args[0] -eq 'api' -and $args[1] -eq 'user') { return 'FrogRim' }
    if ($args[0] -eq 'api' -and $args[1] -eq 'repos/FrogRim/yehyang-studio') { return '{"full_name":"FrogRim/yehyang-studio","private":false}' }
    if ($args[0] -eq 'api' -and $args[1] -like '*/releases/tags/*') {
        $global:mockState.tagLookups++
        Save-MockState
        if ($global:mockPublished) { return '{"id":466493463,"tag_name":"v0.1.0","draft":false}' }
        $global:LASTEXITCODE=1
        return 'gh: Not Found (HTTP 404)'
    }
    if ($args[0] -eq 'api' -and $args[1] -match '^repos/FrogRim/yehyang-studio/releases\?per_page=100&page=(\d+)$') {
        $page = [int]$Matches[1]
        $global:mockState.listPages += $page
        Save-MockState
        if ($page -eq 1) {
            $rows = @(1..100 | ForEach-Object { @{ id=(1000+$_); tag_name=('v9.0.'+$_); draft=$false } })
            return (ConvertTo-Json -InputObject $rows -Compress)
        }
        if ($page -eq 2 -and ($global:mockPublished -or $global:mockState.draftCreated)) {
            return (ConvertTo-Json -InputObject @(@{id=466493463; tag_name='v0.1.0'; draft=(-not $global:mockPublished); assets=$global:mockState.assets}) -Depth 5 -Compress)
        }
        return '[]'
    }
    if ($args[0] -eq 'api' -and $args[1] -eq 'repos/FrogRim/yehyang-studio/releases/466493463') {
        $global:mockState.detailReads++
        Save-MockState
        return (@{ id=466493463; tag_name='v0.1.0'; draft=(-not $global:mockPublished); assets=$global:mockState.assets } | ConvertTo-Json -Depth 5 -Compress)
    }
    if ($args[0] -eq 'release' -and $args[1] -eq 'create') { $global:mockState.draftCreated=$true; $global:mockState.createCalls++ }
    elseif ($args[0] -eq 'release' -and $args[1] -eq 'upload') {
        $file=Get-Item -LiteralPath $args[3]
        $global:mockState.assets += @{name=$file.Name; size=$file.Length; digest=('sha256:' + (Get-FileHash -LiteralPath $file.FullName -Algorithm SHA256).Hash.ToLowerInvariant())}
    }
    elseif ($args[0] -eq 'release' -and $args[1] -eq 'edit') { $global:mockState.published=$true }
    else { throw ('Unexpected mocked gh arguments: ' + ($args -join ' ')) }
    Save-MockState
    return 'MOCK GitHub operation (no network)'
}
& $Publisher -ProjectRoot $Root
exit $LASTEXITCODE
'@
    $mockOutput = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $driver -Publisher (Join-Path $PSScriptRoot 'Publish-GitHub.ps1') -Root $root 2>&1
    $mockCode = $LASTEXITCODE
    Write-Text (Join-Path $root '.work/initial-commit-and-mocked-publication.log') ($mockOutput -join "`n")
    if ($mockCode -ne 0) { $mockOutput | ForEach-Object { Write-Host $_ }; throw 'Mocked initial publication failed.' }
    $mockState = Get-Content -LiteralPath (Join-Path $root '.work/mock-state.json') -Raw | ConvertFrom-Json
    if (-not $mockState.published -or $mockState.assets.Count -ne 4 -or $mockState.pushes -ne 2 -or $mockState.createCalls -ne 1 -or $mockState.detailReads -lt 1 -or $mockState.tagLookups -ne 0 -or $mockState.listPages -notcontains 2) { throw 'Unexpected mocked publication result.' }
    Write-Host 'PASS  Real initial commit and committed-file hash verification; GitHub writes mocked.'
    $mockOutput = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $driver -Publisher (Join-Path $PSScriptRoot 'Publish-GitHub.ps1') -Root $root -ExistingDraft 2>&1
    $mockCode = $LASTEXITCODE
    Write-Text (Join-Path $root '.work/resume-hidden-draft-by-id.log') ($mockOutput -join "`n")
    if ($mockCode -ne 0) { $mockOutput | ForEach-Object { Write-Host $_ }; throw 'Mocked draft resume failed.' }
    $mockState = Get-Content -LiteralPath (Join-Path $root '.work/mock-state.json') -Raw | ConvertFrom-Json
    if (-not $mockState.published -or $mockState.createCalls -ne 0 -or $mockState.detailReads -lt 1 -or $mockState.tagLookups -ne 0 -or $mockState.listPages -notcontains 2) { throw 'Draft resume created another release or did not verify the observed ID.' }
    Write-Host 'PASS  Draft hidden from tag lookup resumes from release page 2 without creating another release.'
    $mockOutput = & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $driver -Publisher (Join-Path $PSScriptRoot 'Publish-GitHub.ps1') -Root $root -Published 2>&1
    $mockCode = $LASTEXITCODE
    Write-Text (Join-Path $root '.work/reject-already-published.log') ($mockOutput -join "`n")
    if ($mockCode -ne 1 -or -not ($mockOutput -join "`n").Contains('This version is already published.')) { $mockOutput | ForEach-Object { Write-Host $_ }; throw 'Published release guard failed.' }
    Write-Host 'PASS  Existing published version is not overwritten (mocked GitHub response).'
    Write-Host ('PASS  All publication validation tests. Logs: ' + $root)
} catch {
    Write-Error -ErrorRecord $_ -ErrorAction Continue
    exit 1
} finally { Set-Location -LiteralPath $prior.Path }
# Rejection cases intentionally return 1. Report the test suite result instead.
exit 0
