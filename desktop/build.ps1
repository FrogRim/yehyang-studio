[CmdletBinding()]
param(
    [string]$Output = (Join-Path $PSScriptRoot '예향Studio.exe')
)
$ErrorActionPreference = 'Stop'
$framework = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$compiler = Join-Path $framework 'csc.exe'
if (-not (Test-Path -LiteralPath $compiler -PathType Leaf)) {
    throw 'Windows .NET Framework 4.8 compiler (x64) was not found.'
}
$outputPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output)
$outputFolder = [IO.Path]::GetDirectoryName($outputPath)
[void][IO.Directory]::CreateDirectory($outputFolder)
$nonce = [Guid]::NewGuid().ToString('N')
$buildManifest = Join-Path ([IO.Path]::GetTempPath()) "YehyangStudio-$nonce.manifest"
$buildIcon = Join-Path ([IO.Path]::GetTempPath()) "YehyangStudio-$nonce.ico"
$manifest = @'
<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0">
  <assemblyIdentity type="win32" name="YehyangStudio" version="1.0.0.0" processorArchitecture="*"/>
  <trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges><requestedExecutionLevel level="asInvoker" uiAccess="false"/></requestedPrivileges></security></trustInfo>
  <application xmlns="urn:schemas-microsoft-com:asm.v3"><windowsSettings>
    <dpiAware xmlns="http://schemas.microsoft.com/SMI/2005/WindowsSettings">true/pm</dpiAware>
    <dpiAwareness xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">PerMonitorV2,PerMonitor</dpiAwareness>
  </windowsSettings></application>
  <compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1"><application>
    <supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/>
  </application></compatibility>
</assembly>
'@
try {
    [IO.File]::WriteAllText($buildManifest, $manifest, [Text.UTF8Encoding]::new($false))
    Add-Type -AssemblyName System.Drawing
    $bitmaps = foreach ($size in 16, 32, 48, 64, 128) {
        $image = [Drawing.Bitmap]::new($size, $size)
        $graphics = [Drawing.Graphics]::FromImage($image)
        $graphics.SmoothingMode = [Drawing.Drawing2D.SmoothingMode]::AntiAlias
        $graphics.ScaleTransform($size / 32.0, $size / 32.0)
        $outline = [Drawing.Pen]::new([Drawing.ColorTranslator]::FromHtml('#241A0D'), 1.8)
        $tileBrush = [Drawing.SolidBrush]::new([Drawing.ColorTranslator]::FromHtml('#F0B965'))
        $ink = [Drawing.SolidBrush]::new([Drawing.ColorTranslator]::FromHtml('#241A0D'))
        $tile = [Drawing.Drawing2D.GraphicsPath]::new()
        $buffer = [IO.MemoryStream]::new()
        try {
            $tile.AddArc(0,0,10,10,180,90)
            $tile.AddArc(21,0,10,10,270,90)
            $tile.AddArc(21,21,10,10,0,90)
            $tile.AddArc(0,21,10,10,90,90)
            $tile.CloseFigure()
            $graphics.FillPath($tileBrush,$tile)
            $graphics.DrawPolygon($outline,[Drawing.Point[]]@([Drawing.Point]::new(5,9),[Drawing.Point]::new(25,5),[Drawing.Point]::new(26,10),[Drawing.Point]::new(6,14)))
            $graphics.DrawLines($outline,[Drawing.Point[]]@([Drawing.Point]::new(6,14),[Drawing.Point]::new(6,25),[Drawing.Point]::new(26,25),[Drawing.Point]::new(26,10)))
            $graphics.DrawLine($outline,10,8,14,12)
            $graphics.DrawLine($outline,17,7,21,11)
            $graphics.FillPolygon($ink,[Drawing.Point[]]@([Drawing.Point]::new(13,15),[Drawing.Point]::new(20,19),[Drawing.Point]::new(13,23)))
            $image.Save($buffer,[Drawing.Imaging.ImageFormat]::Png)
            [pscustomobject]@{ Size = $size; Bytes = $buffer.ToArray() }
        } finally {
            $buffer.Dispose(); $tile.Dispose(); $ink.Dispose(); $tileBrush.Dispose()
            $outline.Dispose(); $graphics.Dispose(); $image.Dispose()
        }
    }
    $iconOut = [IO.BinaryWriter]::new([IO.File]::Create($buildIcon))
    try {
        $iconOut.Write([UInt16]0); $iconOut.Write([UInt16]1); $iconOut.Write([UInt16]$bitmaps.Count)
        $offset = 6 + 16 * $bitmaps.Count
        foreach ($bitmap in $bitmaps) {
            $iconOut.Write([byte]$bitmap.Size); $iconOut.Write([byte]$bitmap.Size)
            $iconOut.Write([UInt16]0); $iconOut.Write([UInt16]1); $iconOut.Write([UInt16]32)
            $iconOut.Write([UInt32]$bitmap.Bytes.Length); $iconOut.Write([UInt32]$offset)
            $offset += $bitmap.Bytes.Length
        }
        foreach ($bitmap in $bitmaps) { $iconOut.Write([byte[]]$bitmap.Bytes) }
    } finally { $iconOut.Dispose() }
    $webview = Join-Path (Split-Path $PSScriptRoot -Parent) 'vendor\webview2'
    $webviewFiles = @('Microsoft.Web.WebView2.Core.dll','Microsoft.Web.WebView2.Wpf.dll','WebView2Loader.dll')
    foreach ($name in $webviewFiles) {
        if (-not (Test-Path -LiteralPath (Join-Path $webview $name) -PathType Leaf)) {
            throw "Missing $name. Run scripts/Get-TestDependencies.ps1 to fetch the pinned WebView2 SDK files."
        }
    }
    $references = @('System.dll','System.Core.dll','System.Drawing.dll','System.Security.dll','System.Web.Extensions.dll','System.Windows.Forms.dll','System.Xaml.dll',
        'WPF\WindowsBase.dll','WPF\PresentationCore.dll','WPF\PresentationFramework.dll')
    $arguments = @('/nologo','/target:winexe','/platform:anycpu','/optimize+','/warn:4','/warnaserror+',
        '/utf8output','/codepage:65001',"/out:$outputPath","/win32manifest:$buildManifest","/win32icon:$buildIcon",
        "/resource:$(Join-Path $PSScriptRoot 'MainWindow.xaml'),Editor.MainWindow.xaml",
        "/resource:$(Join-Path $PSScriptRoot 'DialogStyles.xaml'),Editor.DialogStyles.xaml",
        "/resource:$(Join-Path $PSScriptRoot 'ExportDialog.xaml'),Editor.ExportDialog.xaml",
        "/resource:$(Join-Path $PSScriptRoot 'presets.json'),Editor.presets.json",
        "/resource:$(Join-Path $PSScriptRoot 'WorshipPlayer.html'),Editor.WorshipPlayer.html",
        "/reference:$(Join-Path $webview 'Microsoft.Web.WebView2.Core.dll')",
        "/reference:$(Join-Path $webview 'Microsoft.Web.WebView2.Wpf.dll')")
    $arguments += @($references | ForEach-Object { '/reference:' + (Join-Path $framework $_) })
    $arguments += @('Editor.cs','ExportDialog.cs','CloudDialog.cs','ManualTools.cs','Updates.cs','Presets.cs','WorshipDialog.cs','WorshipPlayer.cs') | ForEach-Object { Join-Path $PSScriptRoot $_ }
    & $compiler @arguments
    if ($LASTEXITCODE -ne 0) { throw "csc failed ($LASTEXITCODE)." }
    foreach ($name in $webviewFiles) { Copy-Item -LiteralPath (Join-Path $webview $name) -Destination $outputFolder -Force }
    Write-Output "PASS  WPF desktop build and C# warning checks: $outputPath"
} finally {
    if ([IO.File]::Exists($buildManifest)) { [IO.File]::Delete($buildManifest) }
    if ([IO.File]::Exists($buildIcon)) { [IO.File]::Delete($buildIcon) }
}
