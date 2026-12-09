[CmdletBinding()]
param([string]$Program = '', [string]$Media = '', [string]$Output = '', [string]$Python = '')
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
if (-not $Program) { $Program = Join-Path $root '.work\ui\YehyangStudio.exe' }
if (-not $Media) { $Media = Join-Path $root 'evaluation\fixtures\congregation.mp4' }
if (-not $Output) { $Output = Join-Path $root '.work\ui' }
if (-not $Python) { $Python = $env:CHURCH_PYTHON }
if (-not $Python) { $Python = (Get-Command python -CommandType Application | Select-Object -First 1).Source }
$settings = Join-Path $Output 'settings'
if (Test-Path -LiteralPath $settings) { Remove-Item -LiteralPath $settings -Recurse -Force }
[void][IO.Directory]::CreateDirectory($settings)
$env:CHURCH_ROOT = $root
$env:CHURCH_PYTHON = $Python
$env:CHURCH_SETTINGS = $settings
Add-Type -AssemblyName WindowsBase,PresentationCore,PresentationFramework,UIAutomationTypes,UIAutomationProvider
$assembly = [Reflection.Assembly]::LoadFrom([IO.Path]::GetFullPath($Program))
$app = [Windows.Application]::new()
$app.ShutdownMode = [Windows.ShutdownMode]::OnExplicitShutdown
$dispatcher = [Windows.Threading.Dispatcher]::CurrentDispatcher
[Threading.SynchronizationContext]::SetSynchronizationContext([Windows.Threading.DispatcherSynchronizationContext]::new($dispatcher))
$flags = [Reflection.BindingFlags]'NonPublic,Instance'
$type = $assembly.GetType('YehyangStudio.Editor')
$script:passed = 0

function Pump([int]$ms = 40) {
    $frame = [Windows.Threading.DispatcherFrame]::new()
    $timer = [Windows.Threading.DispatcherTimer]::new()
    $timer.Interval = [TimeSpan]::FromMilliseconds($ms)
    $timer.add_Tick({$timer.Stop(); $frame.Continue = $false})
    $timer.Start()
    [Windows.Threading.Dispatcher]::PushFrame($frame)
}
function Wait-For([scriptblock]$done, [double]$seconds, [string]$what) {
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while (-not (& $done)) {
        if ($clock.Elapsed.TotalSeconds -gt $seconds) { throw ('FAIL  Timed out waiting for ' + $what) }
        Pump
    }
}
function Check([bool]$ok, [string]$message) {
    if (-not $ok) { throw ('FAIL  ' + $message) }
    $script:passed++
    Write-Output ('PASS  ' + $message)
}
function Get-Field($studio, [string]$name) { ,($type.GetField($name, $flags).GetValue($studio)) }
function Set-Field($studio, [string]$name, $value) { $type.GetField($name, $flags).SetValue($studio, $value) }
function Call($studio, [string]$name, [object[]]$arguments = @()) { ,($type.GetMethod($name, $flags).Invoke($studio, $arguments)) }
function Element($studio, [string]$name) { ,($studio.Window.FindName($name)) }
function Invoke-Button($button) {
    $peer = [Windows.Automation.Peers.ButtonAutomationPeer]::new($button)
    ([Windows.Automation.Provider.IInvokeProvider]$peer.GetPattern([Windows.Automation.Peers.PatternInterface]::Invoke)).Invoke()
    Pump
}
function Press($studio, [string]$name) { Invoke-Button (Element $studio $name) }
function Near([double]$actual, [double]$expected, [double]$tolerance) { [Math]::Abs($actual - $expected) -le $tolerance }
function Scene-Piece($studio) {
    ,((Element $studio 'Tracks').Children | Where-Object { $_ -is [Windows.Controls.Button] -and $_.Tag } | Select-Object -First 1)
}
function Drag-Splitter($splitter, [double]$x, [double]$y) {
    $splitter.RaiseEvent([Windows.Controls.Primitives.DragStartedEventArgs]::new(0, 0))
    $splitter.RaiseEvent([Windows.Controls.Primitives.DragDeltaEventArgs]::new($x, $y))
    $splitter.RaiseEvent([Windows.Controls.Primitives.DragCompletedEventArgs]::new($x, $y, $false))
    Pump 200
}
function Capture($studio, [string]$name) {
    $window = $studio.Window
    $window.UpdateLayout()
    $image = [Windows.Media.Imaging.RenderTargetBitmap]::new([int]$window.ActualWidth, [int]$window.ActualHeight, 96, 96, [Windows.Media.PixelFormats]::Pbgra32)
    $image.Render($window)
    $encoder = [Windows.Media.Imaging.PngBitmapEncoder]::new()
    $encoder.Frames.Add([Windows.Media.Imaging.BitmapFrame]::Create($image))
    $path = Join-Path $Output ($name + '.png')
    $stream = [IO.File]::Create($path)
    try { $encoder.Save($stream) } finally { $stream.Dispose() }
    Write-Output ('CAPTURE ' + $path)
}
function New-Studio {
    $studio = [Activator]::CreateInstance($type)
    $window = $studio.Window
    $window.WindowStartupLocation = [Windows.WindowStartupLocation]::Manual
    $window.Left = -12000; $window.Top = -12000
    $window.ShowActivated = $false; $window.ShowInTaskbar = $false
    $window.Show()
    Wait-For { Get-Field $studio 'ready' } 60 'the editor backend'
    Pump 200
    ,$studio
}
function Close-Studio($studio) {
    if ($null -eq $studio) { return }
    Set-Field $studio 'closingAllowed' $true
    $studio.Window.Close()
    Pump
}

$first = $null; $second = $null
try {
    $updates = $assembly.GetType('YehyangStudio.Updates')
    function Update-Call([string]$name, [object[]]$arguments) { $updates.GetMethod($name, [Reflection.BindingFlags]'NonPublic,Static').Invoke($null, $arguments) }
    $place = [IO.Path]::GetFullPath((Join-Path $Output 'update-check'))
    if (Test-Path -LiteralPath $place) { Remove-Item -LiteralPath $place -Recurse -Force }
    $installRoot = Join-Path $place 'installed'
    $oldFolder = Join-Path $installRoot 'versions\9.0.0'
    $newFolder = Join-Path $installRoot 'versions\9.0.1'
    [void][IO.Directory]::CreateDirectory($oldFolder); [void][IO.Directory]::CreateDirectory($newFolder)
    Check ((Update-Call 'InstalledRoot' @([string]($oldFolder + '\'))) -eq $installRoot) 'A copy inside versions\<version> finds its installation folder.'
    Check ($null -eq (Update-Call 'InstalledRoot' @([string]$place))) 'A copy outside an installation does not look for updates.'
    $versionRecord = Join-Path $installRoot 'current.json'
    [IO.File]::WriteAllText($versionRecord, '{"version":"9.0.1","entry":"editor.exe"}')
    Check ($null -eq (Update-Call 'NewerEntry' @([string]$installRoot, '9.0.0'))) 'A newer version without its program file is not opened.'
    [IO.File]::WriteAllText((Join-Path $newFolder 'editor.exe'), 'x')
    Check ((Update-Call 'NewerEntry' @([string]$installRoot, '9.0.0')) -eq (Join-Path $newFolder 'editor.exe')) 'An older copy finds the newer installed version.'
    Check ($null -eq (Update-Call 'NewerEntry' @([string]$installRoot, '9.0.1'))) 'The newest copy does not open itself again.'
    [IO.File]::WriteAllText($versionRecord, 'not json')
    Check ($null -eq (Update-Call 'NewerEntry' @([string]$installRoot, '9.0.0'))) 'A damaged version record keeps the current copy open.'
    $seen = Join-Path $place 'settings'
    $firstRun = Update-Call 'FirstRunAfterUpdate' @([string]$seen, '9.0.0')
    $updated = Update-Call 'FirstRunAfterUpdate' @([string]$seen, '9.0.1')
    $again = Update-Call 'FirstRunAfterUpdate' @([string]$seen, '9.0.1')
    $older = Update-Call 'FirstRunAfterUpdate' @([string]$seen, '9.0.0')
    Check ((-not $firstRun) -and $updated -and (-not $again) -and (-not $older)) 'The new-version notice shows once, and only after the version goes up.'

    $first = New-Studio
    $import = Element $first 'ImportButton'
    Check ($import.IsVisible -and $import.IsEnabled) 'Add media button is visible and enabled.'

    $task = Call $first 'ImportPaths' @([string[]]@($Media), $false, [double]0)
    Wait-For { $task.IsCompleted -and -not (Get-Field $first 'busy') } 120 'the media import'
    $duration = Get-Field $first 'duration'
    Check (Near $duration 19 0.05) 'The fixture imports as a 19 s timeline.'
    Wait-For { Get-Field $first 'hasFrame' } 60 'the first preview frame'

    $tracks = Element $first 'Tracks'
    $scroll = Element $first 'TimelineScroll'
    $fit = Call $first 'TimeScale'
    Check ((Element $first 'TrackScroll').ComputedVerticalScrollBarVisibility -ne 'Visible') 'Three lanes fit in the default timeline height without a vertical scroll bar.'
    Check ((Near $fit ($tracks.ActualWidth / $duration) 1e-6) -and (Near $scroll.ActualWidth $tracks.ActualWidth 0.5)) 'Fit view shows the whole timeline, and the scroll bar spans the lane width.'
    Check ((-not $scroll.IsEnabled) -and (-not (Element $first 'ZoomOutButton').IsEnabled) -and (Element $first 'ZoomInButton').IsEnabled) 'Fit view: scroll bar and zoom-out are off, zoom-in is on.'
    Capture $first 'ui-fit'

    Press $first 'ZoomInButton'
    Press $first 'ZoomInButton'
    $scale = Call $first 'TimeScale'
    Check (Near ($scale / $fit) 2.25 1e-6) 'Two zoom-in presses scale the timeline by 1.5 x 1.5.'
    Check ($scroll.IsEnabled -and (Element $first 'ZoomOutButton').IsEnabled -and (Element $first 'ZoomFitButton').IsEnabled) 'Zoomed view enables the scroll bar, zoom-out and fit.'
    Check (Near (Scene-Piece $first).Width ($duration * $scale - 1) 0.5) 'The scene clip is drawn at the zoomed width.'

    $before = Call $first 'XToTime' @([double]200)
    Call $first 'ZoomAt' @([double]1.25, [double]200) | Out-Null
    Check (Near (Call $first 'XToTime' @([double]200)) $before 1e-6) 'Pointer-anchored zoom (the Ctrl+wheel path) keeps the time under the pointer in place.'
    $scale = Call $first 'TimeScale'

    $start = Get-Field $first 'viewStart'
    $wheel = [Windows.Input.MouseWheelEventArgs]::new([Windows.Input.Mouse]::PrimaryDevice, 0, -120)
    $wheel.RoutedEvent = [Windows.UIElement]::PreviewMouseWheelEvent
    $tracks.RaiseEvent($wheel)
    Pump
    Check (Near (Get-Field $first 'viewStart') ($start + (Call $first 'VisibleSeconds') / 8) 1e-6) 'The mouse wheel scrolls the zoomed timeline when the lanes fit.'

    $scroll.Value = 6
    Pump
    Check (Near (Get-Field $first 'viewStart') 6 1e-6) 'Moving the scroll bar scrolls the timeline.'
    Check (Near ([Windows.Controls.Canvas]::GetLeft((Scene-Piece $first))) (-6 * $scale) 0.5) 'Clips move left by the scrolled time.'
    $tracks.UpdateLayout()
    $label = (Scene-Piece $first).Content.Children | Where-Object { $_ -is [Windows.Controls.TextBlock] } | Select-Object -First 1
    $labelX = $label.TranslatePoint([Windows.Point]::new(0, 0), $tracks).X
    Check (($labelX -ge 0) -and ($labelX -le 40)) 'The clip name stays at the left edge of the view when the clip start is scrolled out.'

    Call $first 'Seek' @([double]18, $false) | Out-Null
    Pump
    $view = Get-Field $first 'viewStart'
    Check ((18 -ge $view) -and (18 -le $view + (Call $first 'VisibleSeconds')) -and ((Get-Field $first 'playhead').Visibility -eq 'Visible')) 'Seeking outside the zoomed view scrolls the playhead into view.'
    Capture $first 'ui-zoomed'

    Press $first 'ZoomFitButton'
    Check ((-not (Call $first 'Zoomed')) -and ((Get-Field $first 'viewStart') -eq 0) -and (-not $scroll.IsEnabled)) 'The fit button returns to the whole timeline.'

    Call $first 'UserSeek' @([double]2, $false) | Out-Null
    Press $first 'MarkInButton'
    Check ((Near (Get-Field $first 'markIn') 2 1e-6) -and (-not (Element $first 'DeleteRangeButton').IsEnabled)) 'The start mark is set at the playhead; delete waits for the end mark.'
    Call $first 'UserSeek' @([double]5, $false) | Out-Null
    Press $first 'MarkOutButton'
    Check ((Near (Get-Field $first 'markOut') 5 1e-6) -and (Element $first 'DeleteRangeButton').IsEnabled) 'The end mark completes the range and enables range delete.'
    Check ((Get-Field $first 'rangeShade').Visibility -eq 'Visible') 'The range is shaded on the timeline.'
    Capture $first 'ui-range'

    $revision = Get-Field $first 'revision'
    Press $first 'DeleteRangeButton'
    Wait-For { ((Get-Field $first 'revision') -ne $revision) -and -not (Get-Field $first 'busy') } 60 'the range delete'
    Check ((Near (Get-Field $first 'duration') ($duration - 3) 0.05) -and (Near (Get-Field $first 'position') 2 1e-6)) 'Range delete removes 3 s, and the playhead stays at the range start.'
    Check ((-not (Call $first 'HasMark')) -and (Get-Field $first 'canUndo')) 'The marks are cleared, and the delete can be undone.'
    Capture $first 'ui-range-deleted'

    $revision = Get-Field $first 'revision'
    Press $first 'UndoButton'
    Wait-For { ((Get-Field $first 'revision') -ne $revision) -and -not (Get-Field $first 'busy') } 60 'the undo'
    Check (Near (Get-Field $first 'duration') $duration 0.05) 'Undo restores the deleted range.'

    Call $first 'BeginRangeDrag' @([double](Call $first 'TimeToX' @([double]7.3))) | Out-Null
    Check ($null -ne (Get-Field $first 'rangeDrag')) 'A press on an empty timeline area starts a range drag.'
    Call $first 'MoveRangeDrag' @([double](Call $first 'TimeToX' @([double]9.6))) | Out-Null
    Call $first 'EndRangeDrag' | Out-Null
    Check ((Near (Get-Field $first 'markIn') 7.3 0.05) -and (Near (Get-Field $first 'markOut') 9.6 0.05)) 'A drag across the timeline selects that range.'

    Call $first 'BeginRangeDrag' @([double](Call $first 'TimeToX' @([double]12))) | Out-Null
    Call $first 'EndRangeDrag' | Out-Null
    Check ((Near (Get-Field $first 'position') 12 0.05) -and (Near (Get-Field $first 'markOut') 9.6 0.05)) 'A click on the timeline moves the playhead and keeps the range.'

    $chatBox = Element $first 'InputBox'
    [void]$chatBox.Focus()
    Check ([Windows.Input.Keyboard]::FocusedElement -eq $chatBox) 'Setup: the chat box has keyboard focus before the next drag.'
    $edge = Call $first 'TimeToX' @([double](Get-Field $first 'markOut'))
    Call $first 'BeginRangeDrag' @([double]($edge + 2)) | Out-Null
    Call $first 'MoveRangeDrag' @([double](Call $first 'TimeToX' @([double]11))) | Out-Null
    Call $first 'EndRangeDrag' | Out-Null
    Check ((Near (Get-Field $first 'markIn') 7.3 0.05) -and (Near (Get-Field $first 'markOut') 11 0.05)) 'A drag on a range edge moves only that edge.'
    Check ([Windows.Input.Keyboard]::FocusedElement -eq $tracks) 'A press on the timeline moves keyboard focus from the chat box to the timeline.'

    $length = (Get-Field $first 'markOut') - (Get-Field $first 'markIn')
    $source = [Windows.PresentationSource]::FromVisual($first.Window)
    $key = [Windows.Input.KeyEventArgs]::new([Windows.Input.Keyboard]::PrimaryDevice, $source, 0, [Windows.Input.Key]::Delete)
    $key.RoutedEvent = [Windows.Input.Keyboard]::PreviewKeyDownEvent
    $revision = Get-Field $first 'revision'
    $first.Window.RaiseEvent($key)
    Wait-For { ((Get-Field $first 'revision') -ne $revision) -and -not (Get-Field $first 'busy') } 60 'the Delete key'
    Check (Near (Get-Field $first 'duration') ($duration - $length) 0.05) 'The Delete key removes the selected range.'

    Press $first 'MarkInButton'
    $key = [Windows.Input.KeyEventArgs]::new([Windows.Input.Keyboard]::PrimaryDevice, $source, 0, [Windows.Input.Key]::Escape)
    $key.RoutedEvent = [Windows.Input.Keyboard]::PreviewKeyDownEvent
    $first.Window.RaiseEvent($key)
    Pump
    Check (-not (Call $first 'HasMark')) 'The Esc key clears the marks.'

    Press $first 'MarkInButton'
    $status = Element $first 'Status'
    $marked = $status.Text
    Invoke-Button (Scene-Piece $first)
    Check ((-not (Call $first 'HasMark')) -and ($status.Text -ne $marked)) 'Selecting a clip clears the range marks and replaces the range message.'

    $duration = Get-Field $first 'duration'
    Call $first 'BeginRangeDrag' @([double]((Call $first 'TimeToX' @([double]0)) + 3)) | Out-Null
    Call $first 'MoveRangeDrag' @([double](Call $first 'TimeToX' @([double]4))) | Out-Null
    Call $first 'EndRangeDrag' | Out-Null
    Check (((Get-Field $first 'markIn') -eq 0) -and (Near (Get-Field $first 'markOut') 4 0.05)) 'A drag that starts 3 px from the timeline start snaps the range start to 0.'
    $cut = (Get-Field $first 'markOut') - (Get-Field $first 'markIn')
    $revision = Get-Field $first 'revision'
    Press $first 'DeleteRangeButton'
    Wait-For { ((Get-Field $first 'revision') -ne $revision) -and -not (Get-Field $first 'busy') } 60 'the delete at the timeline start'
    Check ((Near (Get-Field $first 'duration') ($duration - $cut) 0.05) -and ((Get-Field $first 'position') -eq 0)) 'Range delete at the timeline start removes the head.'

    $duration = Get-Field $first 'duration'
    Call $first 'BeginRangeDrag' @([double](Call $first 'TimeToX' @([double]($duration - 3)))) | Out-Null
    Call $first 'MoveRangeDrag' @([double]($tracks.ActualWidth + 50)) | Out-Null
    Call $first 'EndRangeDrag' | Out-Null
    Check ((Get-Field $first 'markOut') -eq $duration) 'A drag past the right edge ends the range at the timeline end.'
    $cut = (Get-Field $first 'markOut') - (Get-Field $first 'markIn')
    $revision = Get-Field $first 'revision'
    Press $first 'DeleteRangeButton'
    Wait-For { ((Get-Field $first 'revision') -ne $revision) -and -not (Get-Field $first 'busy') } 60 'the delete at the timeline end'
    Check (Near (Get-Field $first 'duration') ($duration - $cut) 0.05) 'Range delete at the timeline end removes the tail.'

    $end = Get-Field $first 'duration'
    $task = Call $first 'ImportPaths' @([string[]]@($Media), $false, [double]$end)
    Wait-For { $task.IsCompleted -and -not (Get-Field $first 'busy') } 120 'the import that dissolves from the timeline end'
    $duration = Get-Field $first 'duration'
    Call $first 'UserSeek' @([double]($end - 0.4), $false) | Out-Null
    Press $first 'MarkInButton'
    Call $first 'UserSeek' @([double]($end + 2), $false) | Out-Null
    Press $first 'MarkOutButton'
    $revision = Get-Field $first 'revision'
    Press $first 'DeleteRangeButton'
    Wait-For { ((Get-Field $first 'revision') -ne $revision) -and -not (Get-Field $first 'busy') } 60 'the delete that starts inside the dissolve'
    Check ((Near (Get-Field $first 'duration') ($duration - 2.5) 0.05) -and (Element $first 'Status').Text.Contains(' 2.5')) 'A range that starts inside a dissolve is cut from the nearer end of the dissolve, and the status gives the length actually removed.'

    $chat = Element $first 'ChatColumn'
    $chatWidth = $chat.ActualWidth
    Drag-Splitter (Element $first 'ChatSplitter') -150 0
    Check (Near $chat.ActualWidth ($chatWidth + 150) 2) 'Dragging the chat edge 150 px left widens the chat by 150 px.'
    $row = Element $first 'TimelineRow'
    $rowHeight = $row.ActualHeight
    Drag-Splitter (Element $first 'TimelineSplitter') 0 -90
    Check (Near $row.ActualHeight ($rowHeight + 90) 2) 'Dragging the timeline edge 90 px up makes the timeline 90 px taller.'
    $layout = Join-Path $settings 'layout.json'
    Check (Test-Path -LiteralPath $layout) 'The splitter drag saves the layout.'
    $saved = Get-Content -LiteralPath $layout -Raw | ConvertFrom-Json
    Capture $first 'ui-resized'

    $window = $first.Window
    $window.Width = $window.MinWidth; $window.Height = $window.MinHeight
    Pump 300
    $bar = Element $first 'TransportBar'
    $split = Element $first 'SplitButton'
    $right = $split.TranslatePoint([Windows.Point]::new($split.ActualWidth, 0), $bar).X
    Check (([Windows.Controls.Grid]::GetRow((Element $first 'EditTools')) -eq 1) -and ($right -le $bar.ActualWidth + 0.5)) 'At the minimum window size the edit tools wrap to a second line and stay inside the window.'
    $add = $import.TranslatePoint([Windows.Point]::new($import.ActualWidth, $import.ActualHeight), $window.Content)
    Check ($import.IsVisible -and ($add.X -le ([Windows.FrameworkElement]$window.Content).ActualWidth) -and ($add.Y -le ([Windows.FrameworkElement]$window.Content).ActualHeight)) 'At the minimum window size the add media button stays inside the window.'
    Capture $first 'ui-minimum'
    Close-Studio $first; $first = $null

    $second = New-Studio
    $work = (Element $second 'WorkColumn').ActualWidth; $chatWidth = (Element $second 'ChatColumn').ActualWidth
    $preview = (Element $second 'PreviewRow').ActualHeight; $rowHeight = (Element $second 'TimelineRow').ActualHeight
    Check (Near ($chatWidth / ($work + $chatWidth)) $saved.chatShare 0.01) 'A new editor window restores the saved chat width.'
    Check (Near ($rowHeight / ($preview + $rowHeight)) $saved.timelineShare 0.01) 'A new editor window restores the saved timeline height.'
    Capture $second 'ui-restored'
    $cloudFolder = (Resolve-Path -LiteralPath $settings).Path
    $cloudType = $assembly.GetType('YehyangStudio.CloudDialog')
    $cloud = [Activator]::CreateInstance($cloudType, @($second.Window, $cloudFolder))
    $cloud.Window.Show(); Pump 300
    $part = { param($name) $cloudType.GetField($name, [Reflection.BindingFlags]'NonPublic,Public,Instance').GetValue($cloud) }
    $click = [Windows.RoutedEventArgs]::new([Windows.Controls.Primitives.ButtonBase]::ClickEvent)
    Check ((-not (& $part 'Save').IsEnabled) -and (-not (& $part 'Delete').IsEnabled)) 'Internet AI settings open with no key, so Save and Delete are off.'
    (& $part 'Gemini').IsChecked = $true
    Check ((& $part 'Model').Text -eq 'gemini-3.5-flash-lite') 'Choosing Gemini fills in the Gemini model.'
    (& $part 'Key').Password = 'sk-ui-0123456789'
    Check ((-not (& $part 'Save').IsEnabled) -and (& $part 'Validation').Text.Contains('OpenAI (GPT)')) 'An OpenAI key cannot be saved with Google (Gemini) chosen: Save stays off and the message names OpenAI (GPT).'
    (& $part 'OpenAI').IsChecked = $true
    (& $part 'Key').Password = 'AIzaUi0123456789'
    Check ((-not (& $part 'Save').IsEnabled) -and (& $part 'Validation').Text.Contains('Google (Gemini)')) 'A Google key cannot be saved with OpenAI (GPT) chosen.'
    (& $part 'Gemini').IsChecked = $true
    (& $part 'Save').RaiseEvent($click)
    $keyFile = Join-Path $cloudFolder 'cloud-chat.key'
    $keyText = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($keyFile))
    Check (($keyText.IndexOf('AIzaUi0123456789') -lt 0) -and ((& $part 'Key').Password.Length -eq 0) -and (& $part 'Delete').IsEnabled) 'Save stores the key protected, not as text, and clears the key box.'
    Capture $cloud 'ui-cloud-settings'
    (& $part 'OpenAI').IsChecked = $true
    $switched = -not (& $part 'Save').IsEnabled
    (& $part 'Gemini').IsChecked = $true
    Check ($switched -and (& $part 'Save').IsEnabled -and ((& $part 'Model').Text -eq 'gemini-3.5-flash-lite')) 'A key saved for one company is not reused for the other: switching company needs a new key.'
    $env:CHURCH_SETTINGS = $cloudFolder
    Push-Location $root
    try {
        $read = & $Python -B -c 'import json; from church import cloud_ai; print(json.dumps(cloud_ai.stored()))'
        $fallback = & $Python -B -c 'import json; from church import cloud_ai; print(json.dumps(cloud_ai.FALLBACK.strip()))' | ConvertFrom-Json
    } finally { Pop-Location }
    Check ($read -eq '["gemini", "gemini-3.5-flash-lite", "AIzaUi0123456789"]') 'The editor backend reads the key that the dialog saved.'
    (& $part 'Delete').RaiseEvent($click)
    Check ((-not (Test-Path -LiteralPath $keyFile)) -and (-not (Test-Path -LiteralPath (Join-Path $cloudFolder 'cloud-chat.json')))) 'Delete removes the internet AI key and settings.'
    $cloud.Window.Close()
    [IO.File]::WriteAllBytes($keyFile, [byte[]](1, 2, 3))
    [IO.File]::WriteAllText((Join-Path $cloudFolder 'cloud-chat.json'), '{"provider": "openai"}')
    $env:FILMCRAFT_OLLAMA_MODEL = 'off'
    $env:CHURCH_SETTINGS = $null
    try {
        $chatFields = [Collections.Generic.Dictionary[string,object]]::new()
        $chatFields['text'] = 'make it look nicer'; $chatFields['position'] = [double]0
        $backend = Get-Field $second 'backend'
        $chat = $backend.GetType().GetMethod('Request').Invoke($backend, @('chat', $chatFields))
        Wait-For { $chat.IsCompleted } 120 'the chat reply'
        $note = [string]$chat.Result['message']
    } finally { $env:CHURCH_SETTINGS = $cloudFolder }
    Check ($fallback.Length -gt 0 -and $note.Contains($fallback)) 'With no CHURCH_SETTINGS in its environment, the editor still hands its settings folder to the backend, so a damaged stored key is reported in the chat reply.'
    Remove-Item -LiteralPath $keyFile, (Join-Path $cloudFolder 'cloud-chat.json')
    Write-Output ('PASS  ' + $script:passed + ' editor UI checks.')
} finally {
    Close-Studio $first
    Close-Studio $second
    $app.Shutdown()
}
