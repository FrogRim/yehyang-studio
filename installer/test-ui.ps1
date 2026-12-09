[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Fixtures, [string]$Setup = '')
$ErrorActionPreference = 'Stop'
if (-not $Setup) { $Setup = Join-Path $PSScriptRoot 'YehyangStudio-Setup.exe' }
Add-Type -AssemblyName WindowsBase,PresentationCore,PresentationFramework,UIAutomationTypes,UIAutomationProvider
$assembly = [Reflection.Assembly]::LoadFrom([IO.Path]::GetFullPath($Setup))
$app = [Windows.Application]::new()
$app.ShutdownMode = [Windows.ShutdownMode]::OnExplicitShutdown
$dispatcher = [Windows.Threading.Dispatcher]::CurrentDispatcher
[Threading.SynchronizationContext]::SetSynchronizationContext([Windows.Threading.DispatcherSynchronizationContext]::new($dispatcher))
$options = [YehyangStudio.Setup.Options]::new()
$options.Manifest = Join-Path $Fixtures 'first.json'
$options.Root = Join-Path $Fixtures 'ui-installed'
$options.OfflineDirectory = Join-Path $Fixtures 'assets'
$options.NoShortcuts = $true
$options.Log = Join-Path $Fixtures 'ui-install.log'
$flags = [Reflection.BindingFlags]'NonPublic,Instance'
$type = $assembly.GetType('YehyangStudio.Setup.SetupWindow')
$window = [Activator]::CreateInstance($type, $flags, $null, @($options), $null)
$window.WindowStartupLocation = [Windows.WindowStartupLocation]::Manual
$window.Left = -12000; $window.Top = -12000
$window.ShowActivated = $false; $window.ShowInTaskbar = $false
function Private([string]$name) { $type.GetField($name,$flags).GetValue($window) }
function Pump {
    $frame = [Windows.Threading.DispatcherFrame]::new()
    $timer = [Windows.Threading.DispatcherTimer]::new()
    $timer.Interval = [TimeSpan]::FromMilliseconds(50)
    $timer.add_Tick({$timer.Stop(); $frame.Continue = $false})
    $timer.Start()
    [Windows.Threading.Dispatcher]::PushFrame($frame)
}
function Capture([string]$name, [double]$scale = 1.5) {
    $window.UpdateLayout()
    $body = $window.Content
    $image = [Windows.Media.Imaging.RenderTargetBitmap]::new([int]($window.ActualWidth*$scale), [int]($window.ActualHeight*$scale),96*$scale,96*$scale,[Windows.Media.PixelFormats]::Pbgra32)
    $image.Render($window)
    $encoder = [Windows.Media.Imaging.PngBitmapEncoder]::new()
    $encoder.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($image))
    $stream = [IO.File]::Create((Join-Path $Fixtures ($name + '.png')))
    try { $encoder.Save($stream) } finally { $stream.Dispose() }
    Write-Output ('CAPTURE ' + $name + '.png')
}
try {
    $window.Show(); Pump
    Capture 'installer-ready'
    Capture 'installer-ready-100' 1
    $button = Private 'action'
    $peer = [Windows.Automation.Peers.ButtonAutomationPeer]::new($button)
    $invoke = [Windows.Automation.Provider.IInvokeProvider]$peer.GetPattern([Windows.Automation.Peers.PatternInterface]::Invoke)
    $invoke.Invoke()
    $clock = [Diagnostics.Stopwatch]::StartNew()
    do { Pump } while (((Private 'busy') -or -not (Private 'installed')) -and $clock.Elapsed.TotalSeconds -lt 30)
    if (-not (Private 'installed')) { throw ('UI installation failed: ' + (Private 'status').Text) }
    Capture 'installer-complete'
    Capture 'installer-complete-100' 1
    Write-Output 'PASS  Installer UI completed a real offline installation from its install button.'
    $window.Close()
    $options.Update = $true
    $window = [Activator]::CreateInstance($type, $flags, $null, @($options), $null)
    $window.WindowStartupLocation = [Windows.WindowStartupLocation]::Manual
    $window.Left = -12000; $window.Top = -12000
    $window.ShowActivated = $false; $window.ShowInTaskbar = $false
    $window.Show(); Pump
    $checks = @(Select-String -LiteralPath $options.Log -Pattern 'UP_TO_DATE 0.1.0').Count
    $peer = [Windows.Automation.Peers.ButtonAutomationPeer]::new((Private 'action'))
    ([Windows.Automation.Provider.IInvokeProvider]$peer.GetPattern([Windows.Automation.Peers.PatternInterface]::Invoke)).Invoke()
    $clock = [Diagnostics.Stopwatch]::StartNew()
    do { Pump } while ((Private 'busy') -and $clock.Elapsed.TotalSeconds -lt 30)
    if ($null -ne (Private 'installed')) { throw 'The update window reinstalled the version that is already installed.' }
    if (@(Select-String -LiteralPath $options.Log -Pattern 'UP_TO_DATE 0.1.0').Count -ne $checks + 1) { throw ('Update check did not finish: ' + (Private 'status').Text) }
    Capture 'installer-up-to-date'
    Write-Output 'PASS  Update window reports that the installed version is the newest.'
} finally { $window.Close(); $app.Shutdown() }
