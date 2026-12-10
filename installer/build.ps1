[CmdletBinding()]
param([string]$Output = '')
$ErrorActionPreference = 'Stop'
if (-not $Output) { $Output = Join-Path $PSScriptRoot 'YehyangStudio-Setup.exe' }
$framework = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$compiler = Join-Path $framework 'csc.exe'
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) { throw 'The .NET Framework compiler was not found.' }
$outputPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output)
[void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($outputPath))
$references = @('System.dll','System.Core.dll','System.Web.Extensions.dll','System.Xaml.dll',
    'System.IO.Compression.dll','System.IO.Compression.FileSystem.dll',
    'WPF\WindowsBase.dll','WPF\PresentationCore.dll','WPF\PresentationFramework.dll')
$manifest = Join-Path ([IO.Path]::GetTempPath()) ('YehyangSetup-' + [Guid]::NewGuid().ToString('N') + '.manifest')
try {
    [IO.File]::WriteAllText($manifest, '<?xml version="1.0" encoding="UTF-8"?><assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0"><assemblyIdentity type="win32" name="YehyangStudio.Setup" version="0.4.0.0"/><trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges><requestedExecutionLevel level="asInvoker" uiAccess="false"/></requestedPrivileges></security></trustInfo><application xmlns="urn:schemas-microsoft-com:asm.v3"><windowsSettings><dpiAware xmlns="http://schemas.microsoft.com/SMI/2005/WindowsSettings">true/pm</dpiAware></windowsSettings></application></assembly>', [Text.UTF8Encoding]::new($false))
    $arguments = @('/nologo','/target:winexe','/platform:anycpu','/optimize+','/warn:4','/warnaserror+',
        '/utf8output','/codepage:65001',"/out:$outputPath","/win32manifest:$manifest")
    $arguments += @($references | ForEach-Object { '/reference:' + (Join-Path $framework $_) })
    $arguments += Join-Path $PSScriptRoot 'Installer.cs'
    & $compiler @arguments
    if ($LASTEXITCODE -ne 0) { throw "Installer compiler failed ($LASTEXITCODE)." }
    Write-Output "PASS  Installer build and C# warning checks: $outputPath"
} finally { if ([IO.File]::Exists($manifest)) { [IO.File]::Delete($manifest) } }
