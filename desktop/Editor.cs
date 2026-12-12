using System;
using System.Collections;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Shapes;
using System.Windows.Threading;
using Microsoft.Win32;
using Data = System.Collections.Generic.Dictionary<string, object>;
using FilePath = System.IO.Path;

[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8")]
[assembly: AssemblyTitle(YehyangStudio.Entry.ProductName)]
[assembly: AssemblyProduct(YehyangStudio.Entry.ProductName)]
[assembly: AssemblyVersion("0.4.1.0")]
[assembly: AssemblyFileVersion("0.4.1.0")]

namespace YehyangStudio
{
    internal static class Entry
    {
        internal const string ProductName = "예향Studio";

        internal static string SettingsFolder()
        {
            string settings = Environment.GetEnvironmentVariable("CHURCH_SETTINGS");
            if (string.IsNullOrEmpty(settings))
                settings = FilePath.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "YehyangStudio");
            return FilePath.GetFullPath(settings);
        }

        [STAThread]
        public static void Main()
        {
            try
            {
                if (Updates.OpenNewerVersion()) return;
                var app = new Application();
                app.DispatcherUnhandledException += (s, e) =>
                {
                    MessageBox.Show(e.Exception.Message, "편집기 오류", MessageBoxButton.OK, MessageBoxImage.Warning);
                    e.Handled = true;
                };
                app.Run(new Editor().Window);
            }
            catch (Exception ex)
            {
                MessageBox.Show(ex.Message, ProductName, MessageBoxButton.OK, MessageBoxImage.Error);
            }
        }
    }

    internal static class Values
    {
        public static Data Fields(params object[] pairs)
        {
            var value = new Data();
            for (int i = 0; i < pairs.Length; i += 2)
                value[(string)pairs[i]] = pairs[i + 1];
            return value;
        }

        public static object Get(Data from, string key)
        {
            object value;
            return from != null && from.TryGetValue(key, out value) ? value : null;
        }

        public static string Str(Data from, string key)
        {
            return Convert.ToString(Get(from, key), CultureInfo.InvariantCulture) ?? "";
        }

        public static double Num(Data from, string key, double fallback)
        {
            double number;
            return double.TryParse(Str(from, key), NumberStyles.Float, CultureInfo.InvariantCulture, out number)
                && !double.IsNaN(number) && !double.IsInfinity(number) ? number : fallback;
        }

        public static List<Data> Rows(Data from, string key)
        {
            var items = Get(from, key) as IEnumerable;
            return items == null ? new List<Data>() : items.OfType<Data>().ToList();
        }

        public static string Time(double seconds)
        {
            int sec = (int)Math.Max(0, Math.Floor(seconds + 0.0001));
            return sec >= 3600 ? string.Format("{0}:{1:00}:{2:00}", sec / 3600, sec / 60 % 60, sec % 60)
                               : string.Format("{0:00}:{1:00}", sec / 60, sec % 60);
        }
    }

    internal sealed class ServiceFailure : Exception
    {
        public readonly string Details;
        public ServiceFailure(string message, string details) : base(message) { Details = details; }
    }

    internal sealed class Backend
    {
        public readonly string Session;
        private readonly string root;
        private readonly string python;
        private readonly string service;
        private readonly string settings = Entry.SettingsFolder();
        private readonly string sessionParent;
        private int active;

        public Backend()
        {
            string basePath = AppDomain.CurrentDomain.BaseDirectory;
            root = FilePath.GetFullPath(Environment.GetEnvironmentVariable("CHURCH_ROOT") ?? basePath);
            service = FilePath.Combine(root, "church", "service.py");
            python = Environment.GetEnvironmentVariable("CHURCH_PYTHON");
            if (string.IsNullOrEmpty(python))
            {
                string headless = FilePath.Combine(root, "runtime", "pythonw.exe");
                python = File.Exists(headless) ? headless : FilePath.Combine(root, "runtime", "python.exe");
            }
            string temp = FilePath.GetTempPath();
            // Windows' media reader can treat a # in a temporary directory as a URL fragment.
            if (temp.IndexOf('#') >= 0)
            {
                string plainTemp = FilePath.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
                    "AppData","Local","Temp");
                if (plainTemp.IndexOf('#') < 0 && Directory.Exists(plainTemp)) temp = plainTemp;
            }
            sessionParent = FilePath.GetFullPath(FilePath.Combine(temp, Entry.ProductName));
            Session = FilePath.Combine(sessionParent, Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(Session);
        }

        public async Task<Data> Request(string action, Data fields)
        {
            var request = fields == null ? new Data() : new Data(fields);
            request["session"] = Session;
            request["action"] = action;
            Interlocked.Increment(ref active);
            try { return await Task.Run(() => Run(request)); }
            finally { Interlocked.Decrement(ref active); }
        }

        private Data Run(Data request)
        {
            if (!File.Exists(python) || !File.Exists(service))
                throw new FileNotFoundException("편집 엔진을 찾을 수 없습니다. 설치 ZIP 전체를 한 폴더에 풀어 주세요."
                    + Environment.NewLine + (!File.Exists(python) ? python : service));
            var json = new JavaScriptSerializer { MaxJsonLength = 32 * 1024 * 1024, RecursionLimit = 80 };
            var utf8 = new UTF8Encoding(false);
            var start = new ProcessStartInfo
            {
                FileName = python, Arguments = "-B -X utf8 \"" + service + "\"",
                WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = utf8, StandardErrorEncoding = utf8
            };
            start.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
            start.EnvironmentVariables["CHURCH_SETTINGS"] = settings;
            using (var child = Process.Start(start))
            {
                var output = child.StandardOutput.ReadToEndAsync();
                var errors = child.StandardError.ReadToEndAsync();
                byte[] bytes = utf8.GetBytes(json.Serialize(request) + "\n");
                child.StandardInput.BaseStream.Write(bytes, 0, bytes.Length);
                child.StandardInput.BaseStream.Flush();
                child.StandardInput.Close();
                child.WaitForExit();
                string result = output.GetAwaiter().GetResult().Trim();
                string log = errors.GetAwaiter().GetResult().Trim();
                Data response;
                try { response = json.DeserializeObject(result) as Data; }
                catch (Exception ex)
                {
                    throw new InvalidDataException("편집 엔진의 응답을 읽지 못했습니다. " + ex.Message
                        + Environment.NewLine + result + (log.Length > 0 ? Environment.NewLine + log : ""), ex);
                }
                if (response == null || !Equals(Values.Get(response, "ok"), true) || child.ExitCode != 0)
                {
                    string reason = Values.Str(response, "error");
                    if (reason.Length == 0) reason = "편집 엔진이 응답하지 않았습니다 (종료 코드 " + child.ExitCode + ").";
                    throw new ServiceFailure(reason, log);
                }
                return response;
            }
        }

        public void CleanSession()
        {
            string full = FilePath.GetFullPath(Session);
            Guid id;
            if (Interlocked.CompareExchange(ref active, 0, 0) != 0
                || !string.Equals(FilePath.GetDirectoryName(full), sessionParent, StringComparison.OrdinalIgnoreCase)
                || !Guid.TryParseExact(FilePath.GetFileName(full), "N", out id)) return;
            try { if (Directory.Exists(full)) Directory.Delete(full, true); }
            catch (IOException) { }   // A decoder can keep its last frame open briefly.
            catch (UnauthorizedAccessException) { }
        }
    }

    internal sealed class PreviewPart
    {
        public readonly string File;
        public readonly double Start, End;
        public readonly int Revision;

        public PreviewPart(Data result, int rev)
        {
            File = Values.Str(result, "media");
            Start = Values.Num(result, "start", 0);
            End = Values.Num(result, "end", Start);
            Revision = rev;
            if (!System.IO.File.Exists(File) || End <= Start)
                throw new InvalidDataException("미리보기 영상이나 재생 구간을 확인할 수 없습니다.");
        }

        public bool Covers(double time, int rev)
        {
            return rev == Revision && time >= Start - 0.0001 && time < End - 0.0001;
        }
    }

    public sealed partial class Editor
    {
        public Window Window { get; private set; }
        private readonly Backend backend = new Backend();
        private readonly MediaElement player;
        private readonly Slider scrub;
        private readonly TextBox input;
        private readonly Canvas tracks;
        private readonly ScrollViewer trackScroll;
        private readonly ScrollBar timeScroll;
        private readonly ColumnDefinition workColumn, chatColumn;
        private readonly RowDefinition previewRow, timelineRow;
        private readonly string layoutFile;
        private readonly int initialChatItems;
        private readonly DispatcherTimer tick, seekDelay, resizeDelay;
        private readonly SemaphoreSlim renderGate = new SemaphoreSlim(1, 1);
        private List<Data> scenes = new List<Data>(), music = new List<Data>(), captions = new List<Data>();
        private Data project = new Data();
        private StackPanel candidatePanel;
        private Line playhead;
        private int revision = -1, navigation, prefetching = -1;
        private bool busy, dirty, ready, syncSlider, canUndo, hasFrame, playing, candidateMode, closed;
        private bool closingAllowed, deferredClose, confirmation;
        private bool seekWasPlaying;
        private bool canRedo;
        private static readonly string[] ToolButtonIds = { "ToolMedia", "ToolLyrics", "ToolTitles", "ToolEffects", "ToolTransitions", "ToolPortrait" };
        partial void RefreshManualTools();
        partial void ResetManualTools();
        private double duration, position, desired;
        private string selected = "", savedPath = "";
        private PreviewPart current, next;
        private const double ChunkSeconds = 12;

        public Editor()
        {
            using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("Editor.MainWindow.xaml"))
                Window = (Window)XamlReader.Load(stream);
            var bounds = SystemParameters.WorkArea;
            Window.Width = Math.Min(Window.Width, bounds.Width);
            Window.Height = Math.Min(Window.Height, bounds.Height);
            Window.MinWidth = Math.Min(Window.MinWidth, bounds.Width);
            Window.MinHeight = Math.Min(Window.MinHeight, bounds.Height);
            Window.Icon = CreateIcon();
            player = El<MediaElement>("Player");
            scrub = El<Slider>("Scrub");
            input = El<TextBox>("InputBox");
            tracks = El<Canvas>("Tracks");
            trackScroll = El<ScrollViewer>("TrackScroll");
            timeScroll = El<ScrollBar>("TimelineScroll");
            workColumn = (ColumnDefinition)Window.FindName("WorkColumn");
            chatColumn = (ColumnDefinition)Window.FindName("ChatColumn");
            previewRow = (RowDefinition)Window.FindName("PreviewRow");
            timelineRow = (RowDefinition)Window.FindName("TimelineRow");
            layoutFile = FilePath.Combine(Entry.SettingsFolder(), "layout.json");
            RestoreLayout();
            initialChatItems = El<StackPanel>("ChatLog").Children.Count;
            tick = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(80) };
            tick.Tick += (s, e) => UpdatePlayback();
            seekDelay = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(160) };
            seekDelay.Tick += (s, e) =>
            {
                seekDelay.Stop();
                if (Mouse.LeftButton == MouseButtonState.Pressed && scrub.IsMouseCaptureWithin)
                { seekDelay.Start(); return; }
                UserSeek(position, seekWasPlaying);
            };
            resizeDelay = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(70) };
            resizeDelay.Tick += (s, e) => { resizeDelay.Stop(); DrawTracks(); };
            WireEvents();
            SetupPresets();
            UpdateButtons();
        }

        private T El<T>(string name) where T : FrameworkElement
        {
            return (T)Window.FindName(name);
        }

        private static SolidColorBrush ColorBrush(string hex)
        {
            var brush = new SolidColorBrush((Color)ColorConverter.ConvertFromString(hex));
            brush.Freeze();
            return brush;
        }

        private static DrawingImage CreateIcon()
        {
            var group = new DrawingGroup();
            using (var dc = group.Open())
            {
                dc.DrawRoundedRectangle(ColorBrush("#F0B965"), null, new Rect(0, 0, 32, 32), 4, 4);
                var pen = new Pen(ColorBrush("#241A0D"), 1.6);
                dc.DrawGeometry(null, pen, Geometry.Parse("M 5,9 L 26,5 L 27,10 L 6,14 Z M 6,14 L 6,25 L 26,25 L 26,10 M 10,8 L 14,12 M 17,7 L 21,11"));
                dc.DrawGeometry(ColorBrush("#241A0D"), null, Geometry.Parse("M 13,15 L 20,19 L 13,23 Z"));
            }
            group.Freeze();
            return new DrawingImage(group);
        }

        private void WireEvents()
        {
            Window.Loaded += async (s, e) =>
            {
                tick.Start();
                string version = Updates.InstalledVersion();
                if (version != null && Updates.FirstRunAfterUpdate(Entry.SettingsFolder(), version))
                    Post("새 버전(" + version + ")으로 바뀌었습니다.", false);
                string updateProblem = Updates.CheckInBackground();
                await Work("state", null, false);
                if (updateProblem != null) Status("업데이트 확인을 시작하지 못했습니다. " + updateProblem);
            };
            Window.Closing += OnClosing;
            Window.Closed += (s, e) =>
            {
                closed = true; navigation++; tick.Stop(); seekDelay.Stop(); resizeDelay.Stop();
                player.Close(); backend.CleanSession();
            };
            Window.AllowDrop = true;
            Window.PreviewDragOver += (s, e) =>
            {
                if (!e.Data.GetDataPresent(DataFormats.FileDrop)) return;
                e.Effects = !busy && ready ? DragDropEffects.Copy : DragDropEffects.None;
                e.Handled = true;
            };
            Window.Drop += async (s, e) =>
            {
                var paths = e.Data.GetData(DataFormats.FileDrop) as string[];
                if (paths != null && !busy && ready) await ImportPaths(paths, false, position);
            };
            El<Button>("FilesButton").Click += (s, e) => OpenFileMenu();
            El<Button>("SaveButton").Click += async (s, e) => await SaveProject(false);
            El<Button>("WorshipButton").Click += (s, e) => OpenWorship();
            El<Button>("ExportButton").Click += async (s, e) => await Export();
            El<Button>("RedoButton").Click += async (s, e) => await Work("redo", null, false);
            El<Button>("StartButton").Click += (s, e) => UserSeek(0, false);
            for (int i = 0; i < ToolButtonIds.Length; i++)
            {
                int index = i;
                El<Button>(ToolButtonIds[i]).Click += (s, e) => OpenTools(index);
            }
            El<Button>("ImportButton").Click += async (s, e) => await PickImport(false, position);
            El<Button>("PlayButton").Click += (s, e) => TogglePlayback();
            El<Button>("SplitButton").Click += async (s, e) => await Work("split", Values.Fields("position", position), false);
            El<Button>("UndoButton").Click += async (s, e) => await Work("undo", null, false);
            El<Button>("ExitCandidate").Click += (s, e) => Seek(position, false);
            El<Button>("SendButton").Click += async (s, e) => await SendChat();
            El<Button>("ExampleTrim").Click += (s, e) => FillExample((Button)s);
            El<Button>("ExampleMusic").Click += (s, e) => FillExample((Button)s);
            input.TextChanged += (s, e) =>
            {
                El<TextBlock>("Hint").Visibility = input.Text.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
                UpdateButtons();
            };
            input.PreviewKeyDown += async (s, e) =>
            {
                if (e.Key != Key.Enter || (Keyboard.Modifiers & ModifierKeys.Shift) != 0) return;
                e.Handled = true;
                await SendChat();
            };
            Window.PreviewKeyDown += OnKey;
            scrub.ValueChanged += (s, e) =>
            {
                if (syncSlider || !ready || duration <= 0) return;
                if (!seekDelay.IsEnabled) seekWasPlaying = playing && !candidateMode;
                playing = false; player.Pause();
                position = scrub.Value;
                SetClock(); DrawHead(); UpdateButtons();
                seekDelay.Stop(); seekDelay.Start();
            };
            tracks.SizeChanged += (s, e) => { resizeDelay.Stop(); resizeDelay.Start(); };
            tracks.MouseLeftButtonDown += (s, e) =>
            {
                if (!ready || duration <= 0 || tracks.ActualWidth <= 0) return;
                BeginRangeDrag(e.GetPosition(tracks).X);
                e.Handled = true;
            };
            tracks.MouseMove += (s, e) =>
            {
                double x = e.GetPosition(tracks).X;
                if (rangeDrag != null) { MoveRangeDrag(x); e.Handled = true; }
                else tracks.Cursor = RangeAnchorNear(x).HasValue ? Cursors.SizeWE : null;
            };
            tracks.MouseLeftButtonUp += (s, e) =>
            {
                if (rangeDrag == null) return;
                MoveRangeDrag(e.GetPosition(tracks).X);
                EndRangeDrag();
                e.Handled = true;
            };
            tracks.LostMouseCapture += (s, e) => CancelRangeDrag();
            El<Border>("TimelinePanel").PreviewMouseWheel += (s, e) => OnTimelineWheel(e);
            timeScroll.ValueChanged += (s, e) => { if (!syncTimeScroll) ScrollTimeline(timeScroll.Value); };
            El<Button>("ZoomInButton").Click += (s, e) => ZoomStep(ZoomButtonStep);
            El<Button>("ZoomOutButton").Click += (s, e) => ZoomStep(1 / ZoomButtonStep);
            El<Button>("ZoomFitButton").Click += (s, e) => FitTimeline();
            El<Button>("MarkInButton").Click += (s, e) => MarkRange(true);
            El<Button>("MarkOutButton").Click += (s, e) => MarkRange(false);
            El<Button>("DeleteRangeButton").Click += async (s, e) => await DeleteRange();
            El<GridSplitter>("ChatSplitter").DragCompleted += (s, e) => SaveLayout();
            El<GridSplitter>("TimelineSplitter").DragStarted += (s, e) => UnlockTimelineHeight();
            El<GridSplitter>("TimelineSplitter").DragCompleted += (s, e) => { ShareRows(); SaveLayout(); };
            El<Grid>("TransportBar").SizeChanged += (s, e) => { if (e.WidthChanged) ArrangeTransport(); };
            El<TextBlock>("Clock").SizeChanged += (s, e) => { if (e.WidthChanged) ArrangeTransport(); };
            player.MediaOpened += (s, e) =>
            {
                if (closed || current == null) return;
                hasFrame = true;
                if (playing) player.Play(); else player.Pause();
                player.Position = TimeSpan.FromSeconds(Math.Max(0, desired - current.Start));
                Notice(candidateMode ? "후보 미리보기" : "");
                UpdateButtons(); MaybePrefetch();
            };
            player.MediaEnded += (s, e) => EndPart();
            player.MediaFailed += (s, e) =>
            {
                if (closed || current == null) return;
                hasFrame = false; playing = false; current = null;
                string message = "미리보기를 재생하지 못했습니다. " + e.ErrorException.Message;
                Notice("미리보기를 재생하지 못했습니다"); Status(message); Post(message, false);
                UpdateButtons();
            };
        }

        private async void OnKey(object sender, KeyEventArgs e)
        {
            if (e.Handled || busy || !ready) return;
            bool ctrl = (Keyboard.Modifiers & ModifierKeys.Control) != 0;
            bool inText = Keyboard.FocusedElement is TextBox;
            if (ctrl && e.Key == Key.O) { e.Handled = true; await OpenProject(); }
            else if (ctrl && e.Key == Key.S) { e.Handled = true; await SaveProject((Keyboard.Modifiers & ModifierKeys.Shift) != 0); }
            else if (ctrl && e.Key == Key.E) { e.Handled = true; await Export(); }
            else if (!inText && ctrl && (e.Key == Key.Y || e.Key == Key.Z && (Keyboard.Modifiers & ModifierKeys.Shift) != 0))
            { e.Handled = true; if (canRedo) await Work("redo", null, false); }
            else if (!inText && ctrl && e.Key == Key.Z) { e.Handled = true; if (canUndo) await Work("undo", null, false); }
            else if (!inText && e.Key == Key.Home && duration > 0) { e.Handled = true; UserSeek(0, false); }
            else if (!inText && e.Key == Key.Delete && HasRange()) { e.Handled = true; await DeleteRange(); }
            else if (!inText && e.Key == Key.Escape && trackDrag == null && effectPlacement == null && (rangeDrag != null || HasMark()))
            {
                e.Handled = true;
                if (rangeDrag != null) tracks.ReleaseMouseCapture();
                else ClearRange();
            }
            else if (!inText && e.Key == Key.Delete && tracks.IsKeyboardFocusWithin && selected.Length > 0
                && Keyboard.FocusedElement is Button && Equals(((Button)Keyboard.FocusedElement).Tag, selected))
            {
                e.Handled = true;
                await Work("edit", Values.Fields("operations", new[] { Values.Fields("op", "remove_clip", "clip", selected) },
                    "revision", revision, "position", position), false);
            }
            else if (!inText && e.Key == Key.Space && !(Keyboard.FocusedElement is Button))
            { e.Handled = true; TogglePlayback(); }
            else if (!inText && !scrub.IsKeyboardFocusWithin && (e.Key == Key.Left || e.Key == Key.Right))
            {
                e.Handled = true;
                bool resume = playing && !candidateMode;
                double step = resume ? 1 : 1.0 / 30;
                UserSeek(Clamp(position + (e.Key == Key.Left ? -step : step)), resume);
            }
        }

        private void OpenFileMenu()
        {
            var menu = new ContextMenu { PlacementTarget = El<Button>("FilesButton"), Placement = PlacementMode.Bottom,
                FontFamily = Window.FontFamily, FontSize = 14 };
            AddMenu(menu, "새 프로젝트", "", async () => { if (await ConfirmSave()) await Work("new", null, false); });
            AddMenu(menu, "프로젝트 열기…", "Ctrl+O", async () => await OpenProject());
            AddMenu(menu, "프로젝트 저장", "Ctrl+S", async () => { await SaveProject(false); });
            AddMenu(menu, "다른 이름으로 저장…", "Ctrl+Shift+S", async () => { await SaveProject(true); });
            AddMenu(menu, "원본과 함께 묶어 저장…", "", async () => await BundleProject());
            menu.Items.Add(new Separator());
            AddMenu(menu, "영상 내보내기…", "Ctrl+E", async () => await Export());
            menu.Items.Add(new Separator());
            AddMenu(menu, "인터넷 AI 설정…", "", OpenCloudSettings);
            AddMenu(menu, "업데이트 확인…", "", CheckForUpdate);
            menu.IsOpen = true;
        }

        private Task OpenCloudSettings()
        {
            new CloudDialog(Window, Entry.SettingsFolder()).Window.ShowDialog();
            return Task.FromResult(true);
        }

        private Task CheckForUpdate()
        {
            if (busy) return Task.FromResult(false);
            string setup = FilePath.Combine(AppDomain.CurrentDomain.BaseDirectory, "YehyangStudio-Setup.exe");
            if (!File.Exists(setup))
            {
                MessageBox.Show(Window,
                    "이 버전에는 업데이트 설치 파일이 없습니다. GitHub의 FrogRim/yehyang-studio에서 새 설치 파일을 받아 주세요.",
                    "예향Studio 업데이트", MessageBoxButton.OK, MessageBoxImage.Information);
                return Task.FromResult(false);
            }
            try
            {
                string root = Updates.InstalledRoot(AppDomain.CurrentDomain.BaseDirectory);
                string arguments = root == null ? "--update" : "--update --root \"" + root + "\"";
                Process.Start(new ProcessStartInfo(setup, arguments) { UseShellExecute = true });
            }
            catch (Exception ex)
            {
                MessageBox.Show(Window, "업데이트 창을 열지 못했습니다.\n" + ex.Message,
                    "예향Studio 업데이트", MessageBoxButton.OK, MessageBoxImage.Warning);
            }
            return Task.FromResult(true);
        }

        private static void AddMenu(ContextMenu menu, string title, string shortcut, Func<Task> fn)
        {
            var item = new MenuItem { Header = title, InputGestureText = shortcut, Padding = new Thickness(9,5,10,5) };
            item.Click += async (s, e) => await fn();
            menu.Items.Add(item);
        }

        private const string VideoFiles = "*.mp4;*.mov;*.m4v;*.mkv;*.avi;*.webm;*.wmv;*.mts;*.m2ts";

        private async Task PickImport(bool onlyMusic, double at, Data options = null)
        {
            if (busy) return;
            bool portion = !onlyMusic && Values.Get(options,"srcStart") != null && Values.Get(options,"srcEnd") != null;
            var picker = new OpenFileDialog
            {
                Title = portion ? "사용할 구간이 들어 있는 영상 선택" : onlyMusic ? "배경 음악 선택" : "영상, 사진, 음악 추가",
                Multiselect = !portion, CheckFileExists = true,
                Filter = portion ? "영상 파일|" + VideoFiles + "|모든 파일|*.*" : onlyMusic
                    ? "음악 파일|*.mp3;*.wav;*.m4a;*.aac;*.flac;*.ogg;*.opus;*.wma;*.aif;*.aiff|모든 파일|*.*"
                    : "영상, 사진, 음악|" + VideoFiles + ";*.jpg;*.jpeg;*.png;*.bmp;*.webp;*.gif;*.tif;*.tiff;*.mp3;*.wav;*.m4a;*.aac;*.flac;*.ogg;*.opus;*.wma;*.aif;*.aiff|모든 파일|*.*"
            };
            if (picker.ShowDialog(Window) != true) return;
            if (portion)
                await Work("import", Values.Fields("paths",picker.FileNames,"position",at,"musicOnly",false,
                    "srcStart", options["srcStart"], "srcEnd", options["srcEnd"]), false);
            else await ImportPaths(picker.FileNames, onlyMusic, at);
        }

        private Task<Data> ImportPaths(string[] paths, bool onlyMusic, double at)
        {
            return Work("import", Values.Fields("paths", paths, "musicOnly", onlyMusic, "position", at), false);
        }

        private async Task PickReference()
        {
            if (busy) return;
            var picker = new OpenFileDialog
            {
                Title = "참고 영상 선택", CheckFileExists = true,
                Filter = "참고 영상|" + VideoFiles + "|모든 파일|*.*"
            };
            if (picker.ShowDialog(Window) == true)
                await Work("reference", Values.Fields("path", picker.FileName), true);
        }

        private const string ProjectFilter = "FilmCraft 프로젝트 (*.fcproj)|*.fcproj|모든 파일|*.*";

        private async Task OpenProject()
        {
            if (busy) return;
            var picker = new OpenFileDialog { Title = "프로젝트 열기", Filter = ProjectFilter, CheckFileExists = true };
            if (picker.ShowDialog(Window) != true || !await ConfirmSave()) return;
            await Work("open", Values.Fields("path", picker.FileName), false);
        }

        private async Task<bool> SaveProject(bool saveAs)
        {
            if (busy) return false;
            string path = savedPath;
            if (saveAs || string.IsNullOrEmpty(path))
            {
                var picker = new SaveFileDialog { Title = "프로젝트 저장", Filter = ProjectFilter, DefaultExt = ".fcproj",
                    AddExtension = true, OverwritePrompt = true, FileName = path.Length > 0 ? FilePath.GetFileName(path) : "새 프로젝트.fcproj" };
                if (picker.ShowDialog(Window) != true) return false;
                path = picker.FileName;
            }
            return await Work("save", Values.Fields("path", path), false) != null;
        }

        private async Task BundleProject()
        {
            if (busy || duration <= 0) { Status("먼저 프로젝트에 자료를 추가해 주세요."); return; }
            var picker = new SaveFileDialog { Title = "원본과 프로젝트 묶어 저장", Filter = "원본 포함 프로젝트 (*.zip)|*.zip",
                DefaultExt = ".zip", AddExtension = true, OverwritePrompt = true,
                FileName = (savedPath.Length > 0 ? FilePath.GetFileNameWithoutExtension(savedPath) : "예배 영상") + " 원본 포함.zip" };
            if (picker.ShowDialog(Window) == true) await Work("bundle", Values.Fields("path", picker.FileName), true);
        }

        private async Task<bool> ConfirmSave()
        {
            if (!dirty) return true;
            var answer = MessageBox.Show(Window, "프로젝트에 저장하지 않은 편집이 있습니다. 지금 저장할까요?",
                "편집 내용 저장", MessageBoxButton.YesNoCancel, MessageBoxImage.Question, MessageBoxResult.Yes);
            if (answer == MessageBoxResult.Yes) return await SaveProject(false);
            return answer == MessageBoxResult.No;
        }

        private async void OnClosing(object sender, CancelEventArgs e)
        {
            if (closingAllowed) return;
            if (!busy && !dirty) return;
            e.Cancel = true;
            if (confirmation) return;
            if (busy)
            {
                if (!deferredClose)
                    deferredClose = MessageBox.Show(Window, "진행 중인 작업이 끝나면 창을 닫을까요?",
                        "작업 진행 중", MessageBoxButton.YesNo, MessageBoxImage.Question) == MessageBoxResult.Yes;
                return;
            }
            confirmation = true;
            bool allow = false;
            try { allow = await ConfirmSave(); }
            finally { confirmation = false; }
            if (allow)
            {
                closingAllowed = true;
                CloseAfterEvent();
            }
        }

        private void FillExample(Button button)
        {
            input.Text = Convert.ToString(button.Content);
            input.CaretIndex = input.Text.Length;
            input.Focus();
        }

        private async Task SendChat()
        {
            string text = input.Text.Trim();
            if (busy || !ready || text.Length == 0) return;
            input.Clear();
            await SendText(text);
        }

        private async Task SendText(string text)
        {
            Post(text, true);
            El<StackPanel>("Examples").Visibility = Visibility.Collapsed;
            await Work("chat", Values.Fields("text", text, "position", position,
                "selected", selected.Length == 0 ? null : selected), true);
            if (!closed) input.Focus();
        }

        private void OpenWorship()
        {
            if (busy) return;
            PauseHere();
            new WorshipDialog(Window, Entry.SettingsFolder(), fields => backend.Request("worship", fields)).Window.ShowDialog();
        }

        private async Task<Data> Work(string action, Data fields, bool reply)
        {
            if (busy || closed) return null;
            busy = true;
            if (action != "state") PauseHere();
            string activity;
            switch (action)
            {
                case "export": activity = "영상을 내보내고 있습니다…"; break;
                case "import": activity = "자료를 읽고 있습니다…"; break;
                case "open": activity = "프로젝트를 열고 있습니다…"; break;
                case "save": activity = "프로젝트를 저장하고 있습니다…"; break;
                case "bundle": activity = "원본 파일과 프로젝트를 ZIP으로 묶고 있습니다…"; break;
                case "chat": activity = "편집 요청을 확인하고 있습니다…"; break;
                case "reference": activity = "참고 영상의 화면과 소리를 확인하고 있습니다…"; break;
                case "choose": activity = "선택한 구간을 확인하고 있습니다…"; break;
                case "auto_lyrics": case "align_lyrics": activity = "찬양을 듣고 가사 시간을 찾고 있습니다…"; break;
                case "import_srt": activity = "SRT 자막을 읽고 있습니다…"; break;
                default: activity = "편집 내용을 확인하고 있습니다…"; break;
            }
            El<TextBlock>("ChatProgress").Text = activity;
            El<TextBlock>("ChatProgress").Visibility = Visibility.Visible;
            Status(activity); UpdateButtons();
            Data result = null;
            string effect = "";
            try
            {
                result = await backend.Request(action, fields);
                if (closed) return null;
                ready = true;
                effect = Values.Str(result, "effect");
                bool candidatePreview = (action == "choose" && Values.Str(fields, "mode") == "preview")
                    || (action == "chat" && effect == "audition");
                if (candidatePreview)
                {
                    var part = new PreviewPart(result, revision);
                    navigation++; next = null;
                    PlayPart(part, part.Start, true, true);
                }
                else RecordState(result, action, fields);
                string message = Values.Str(result, "message");
                if (message.Length > 0)
                {
                    Status(message);
                    if (reply) Post(message, false);
                }
                else Status(action == "state" ? "준비" : "작업을 마쳤습니다.");
                if (!candidatePreview)
                {
                    var candidates = Values.Rows(result, "candidates");
                    if (candidates.Count > 0) ShowCandidates(candidates);
                    else if (Equals(Values.Get(result,"hasCandidates"),false) || effect == "seek")
                        RemoveCandidates();
                }
            }
            catch (Exception ex)
            {
                ReportError(ex); result = null;
            }
            finally
            {
                busy = false;
                El<TextBlock>("ChatProgress").Visibility = Visibility.Collapsed;
                UpdateButtons();
            }
            if (deferredClose && !closed)
            {
                deferredClose = false;
                CloseAfterEvent();
                return result;
            }
            if (result != null && action == "chat")
            {
                double at = Values.Num(result, "position", Values.Num(result, "at", position));
                switch (effect)
                {
                    case "import": case "music": await PickImport(effect == "music", at, result); break;
                    case "reference": await PickReference(); break;
                    case "save": await SaveProject(false); break;
                    case "open": await OpenProject(); break;
                    case "export": await Export(); break;
                    case "undo": await Work("undo", null, false); break;
                    case "redo": await Work("redo", null, false); break;
                    case "lyrics_tools": OpenTools(1); break;
                    case "tools":
                        int tab = (int)Values.Num(result, "tab", -1);
                        if (tab >= 0 && tab < ToolButtonIds.Length) OpenTools(tab);
                        break;
                    case "import_srt":
                        var srt = new OpenFileDialog { Title = "SRT 자막 가져오기", Filter = "SRT 자막 (*.srt)|*.srt", CheckFileExists = true };
                        if (srt.ShowDialog(Window) == true)
                            await Work("import_srt", Values.Fields("path", srt.FileName), true);
                        break;
                    case "seek": Seek(at, false); break;
                }
            }
            return result;
        }

        // The Closing event must finish before it is safe to close the window again.
        private void CloseAfterEvent()
        {
            Window.Dispatcher.BeginInvoke(new Action(Window.Close));
        }

        private void RecordState(Data result, string action, Data fields)
        {
            int before = revision;
            revision = (int)Values.Num(result, "revision", revision);
            if (Values.Get(result, "project") is Data)
            {
                project = (Data)result["project"];
                music = Values.Rows(project, "music");
                captions = Values.Rows(project, "captions");
            }
            if (result.ContainsKey("timeline")) scenes = Values.Rows(result, "timeline");
            duration = Math.Max(0, Values.Num(result, "duration", duration));
            bool changed = before != revision || action == "open" || Values.Str(result, "effect") == "changed";
            if (action == "new" || action == "open")
            {
                ResetManualTools();
                var log = El<StackPanel>("ChatLog").Children;
                if (log.Count > initialChatItems) log.RemoveRange(initialChatItems, log.Count - initialChatItems);
                El<StackPanel>("Examples").Visibility = action == "new" ? Visibility.Visible : Visibility.Collapsed;
                pixelsPerSecond = 0; viewStart = 0;
            }
            if (action == "new") { savedPath = ""; dirty = false; }
            else if (action == "save" || action == "open")
            {
                savedPath = Values.Str(fields, "path"); dirty = false;
            }
            else if (changed && before >= 0 && action != "state") dirty = true;
            object undo = Values.Get(result, "canUndo") ?? Values.Get(result, "can_undo");
            if (undo is bool) canUndo = (bool)undo;
            else if (action == "open" || action == "state") canUndo = false;
            else if (changed) canUndo = true;
            canRedo = Equals(Values.Get(result,"canRedo") ?? Values.Get(result,"can_redo"), true);

            if (!scenes.Any(row => Values.Str(row, "id") == selected)) selected = "";
            position = Clamp(Values.Num(result, "position", action == "open" ? 0 : position));
            SetClock();
            if (changed)
            {
                navigation++; next = null; current = null; hasFrame = false;
                candidateMode = false; playing = false;
                player.Close(); player.Visibility = Visibility.Hidden;
                El<Button>("ExitCandidate").Visibility = Visibility.Collapsed;
                RemoveCandidates();
                markIn = markOut = double.NaN;
                DrawTracks();
                if (duration > 0) Seek(position, false); else Notice("");
            }
            El<StackPanel>("EmptyViewer").Visibility = duration > 0 ? Visibility.Collapsed : Visibility.Visible;
            string name = savedPath.Length == 0 ? "새 프로젝트" : FilePath.GetFileName(savedPath);
            El<TextBlock>("ProjectName").Text = name + (dirty ? " (저장 안 됨)" : "");
            El<TextBlock>("ProjectName").ToolTip = savedPath.Length > 0 ? savedPath : name;
            Window.Title = name + (dirty ? " *" : "") + " — " + Entry.ProductName;
        }

        private Brush Theme(string key)
        {
            return (Brush)Window.FindResource(key);
        }

        private void Post(string text, bool user)
        {
            if (string.IsNullOrEmpty(text)) return;
            var turn = new StackPanel();
            turn.Children.Add(new TextBlock
            {
                Text = user ? "내 요청" : Entry.ProductName, FontSize = 11, FontWeight = FontWeights.SemiBold,
                Foreground = Theme(user ? "Accent" : "Muted")
            });
            turn.Children.Add(new TextBlock
            {
                Text = text, TextWrapping = TextWrapping.Wrap, LineHeight = 23, FontSize = 14,
                Foreground = Theme("Ink"), Margin = new Thickness(0,2,0,0)
            });
            var entry = new Border
            {
                Child = turn, Background = user ? Theme("SurfaceRaised") : Brushes.Transparent,
                BorderBrush = Theme("Accent"), BorderThickness = user ? new Thickness(2,0,0,0) : new Thickness(0),
                Padding = user ? new Thickness(9,5,8,7) : new Thickness(0,3,2,1),
                Margin = new Thickness(0,4,2,5)
            };
            El<StackPanel>("ChatLog").Children.Add(entry);
            ScrollChat();
        }

        private void ReportError(Exception error)
        {
            Status(error.Message); Post(error.Message, false);
            var serviceError = error as ServiceFailure;
            if (serviceError == null || string.IsNullOrWhiteSpace(serviceError.Details)) return;
            var detail = new TextBox { Text = serviceError.Details, IsReadOnly = true, TextWrapping = TextWrapping.Wrap,
                MaxHeight = 140, Padding = new Thickness(5), VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                FontSize = 12, FontFamily = new FontFamily("Consolas, Malgun Gothic") };
            var expand = new Expander { Header = "오류 세부 정보", Content = detail, FontSize = 12, Margin = new Thickness(3,0,12,5) };
            El<StackPanel>("ChatLog").Children.Add(expand); ScrollChat();
        }

        private void ScrollChat()
        {
            Window.Dispatcher.BeginInvoke(DispatcherPriority.Background, new Action(() => El<ScrollViewer>("ChatScroll").ScrollToEnd()));
        }

        private void RemoveCandidates()
        {
            if (candidatePanel == null) return;
            El<StackPanel>("ChatLog").Children.Remove(candidatePanel); candidatePanel = null;
        }

        private void ShowCandidates(List<Data> rows)
        {
            RemoveCandidates();
            candidatePanel = new StackPanel { Margin = new Thickness(0,1,2,6) };
            for (int i = 0; i < rows.Count; i++)
            {
                var item = rows[i];
                int index = i;
                var panel = new StackPanel();
                panel.Children.Add(new TextBlock { Text = (i+1) + ". " + Values.Str(item,"label"), FontWeight = FontWeights.SemiBold,
                    Foreground = Theme("Ink"), TextWrapping = TextWrapping.Wrap });
                var buttons = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0,4,0,0) };
                string range = TimeDetail(Values.Num(item,"start",0)) + "–" + TimeDetail(Values.Num(item,"end",0));
                var previewButton = new Button { Content = "▶  " + range, ToolTip = "이 후보 구간을 짧게 재생합니다", Style = (Style)Window.FindResource("SmallButton") };
                var applyButton = new Button { Content = item.ContainsKey("file") ? "이 편집본 사용" : "이 구간 적용", Margin = new Thickness(5,0,0,0), Style = (Style)Window.FindResource("SmallButton") };
                AutomationProperties.SetName(previewButton, (i+1) + "번 후보 미리보기");
                AutomationProperties.SetName(applyButton, (i+1) + "번 후보 적용");
                previewButton.Click += async (s,e) => await Work("choose", Values.Fields("index",index,"mode","preview"), false);
                applyButton.Click += async (s,e) =>
                {
                    var result = await Work("choose", Values.Fields("index",index,"mode","apply"), true);
                    if (result != null)
                    {
                        RemoveCandidates();
                        if (Values.Str(result, "effect") == "seek") Seek(Values.Num(result, "position", position), false);
                    }
                };
                buttons.Children.Add(previewButton); buttons.Children.Add(applyButton); panel.Children.Add(buttons);
                candidatePanel.Children.Add(new Border { Child = panel, BorderBrush = Theme("Line"), BorderThickness = new Thickness(1),
                    Background = Theme("Field"), CornerRadius = new CornerRadius(2), Margin = new Thickness(0,3,0,1),
                    Padding = new Thickness(8,7,8,8) });
            }
            El<StackPanel>("ChatLog").Children.Add(candidatePanel);
            ScrollChat();
        }

        private double Clamp(double at)
        {
            return Math.Max(0, Math.Min(duration, at));
        }

        private void UserSeek(double at, bool play)
        {
            var scene = scenes.LastOrDefault(row => at >= Values.Num(row,"at",0) && at < Values.Num(row,"end",0));
            string id = Values.Str(scene,"id");
            if (selected != id) { selected = id; DrawTracks(); }
            Seek(at,play);
        }

        private void TogglePlayback()
        {
            if (!ready || duration <= 0) return;
            if (playing)
            {
                PauseHere(); UpdateButtons(); return;
            }
            if (candidateMode && current != null)
            {
                TimeSpan offset = player.Position.TotalSeconds >= Math.Max(0, current.End-current.Start-0.06)
                    ? TimeSpan.Zero : player.Position;
                playing = true; player.Play(); player.Position = offset; UpdateButtons(); return;
            }
            Seek(position >= duration-0.025 ? 0 : position, true);
        }

        private void PauseHere()
        {
            if (hasFrame && current != null && playing)
            {
                var offset = player.Position;
                player.Pause();
                player.Position = offset;
                if (!candidateMode)
                {
                    position = Clamp(current.Start + offset.TotalSeconds);
                    SetClock(); DrawHead();
                }
            }
            else player.Pause();
            playing = false;
        }

        private async void Seek(double at, bool play)
        {
            if (closed || duration <= 0) return;
            seekDelay.Stop();
            int id = ++navigation;
            int rev = revision;
            playing = play;
            position = Clamp(at);
            // The last playable frame precedes the sequence's exclusive end.
            double target = Math.Min(position, Math.Max(0, duration-0.04));
            desired = target;
            SetClock(); DrawHead(); RevealPlayhead(false);
            bool wasCandidate = candidateMode;
            candidateMode = false;
            El<Button>("ExitCandidate").Visibility = Visibility.Collapsed;
            UpdateButtons();
            if (!wasCandidate && current != null && current.Covers(target, revision))
            {
                if (hasFrame)
                {
                    if (playing) player.Play(); else player.Pause();
                    // MediaElement can reset to its previous frame when the transport mode changes.
                    player.Position = TimeSpan.FromSeconds(Math.Max(0, target-current.Start));
                    Notice(""); MaybePrefetch();
                }
                return;
            }
            if (next != null && next.Covers(target, revision))
            {
                var cached = next; next = null;
                PlayPart(cached, target, play, false); return;
            }
            hasFrame = false; current = null; player.Pause(); player.Visibility = Visibility.Hidden;
            Notice("미리보기를 준비하고 있습니다…");
            await renderGate.WaitAsync();
            try
            {
                if (closed || id != navigation || revision != rev) return;
                if (next != null && next.Covers(target, rev))
                {
                    var cached = next; next = null;
                    PlayPart(cached, target, playing, false); return;
                }
                double start = Math.Floor(target/ChunkSeconds)*ChunkSeconds;
                var result = await backend.Request("preview", Values.Fields("position",start,"seconds",ChunkSeconds));
                if (closed || id != navigation || revision != rev) return;
                if (result.ContainsKey("revision") && (int)Values.Num(result,"revision",rev) != rev) return;
                PlayPart(new PreviewPart(result,rev), target, playing, false);
            }
            catch (Exception ex)
            {
                if (closed || id != navigation) return;
                playing = false; Notice("미리보기를 준비하지 못했습니다");
                ReportError(ex); UpdateButtons();
            }
            finally { renderGate.Release(); }
        }

        private void PlayPart(PreviewPart part, double at, bool play, bool candidate)
        {
            current = part; desired = Math.Max(part.Start, Math.Min(at, part.End));
            hasFrame = false; playing = play; candidateMode = candidate;
            El<Button>("ExitCandidate").Visibility = candidate ? Visibility.Visible : Visibility.Collapsed;
            Notice(candidate ? "후보 미리보기" : "미리보기를 여는 중…");
            player.Visibility = Visibility.Visible;
            var source = new Uri(FilePath.GetFullPath(part.File), UriKind.Absolute);
            // Close even identical URIs, so reopening an ended clip raises MediaOpened.
            player.Close();
            player.Source = source;
            player.Pause();
            SetClock(); UpdateButtons();
        }

        private async void MaybePrefetch()
        {
            if (closed || !playing || candidateMode || current == null || !hasFrame) return;
            if (current.End >= duration-0.04 || (next != null && next.Covers(current.End,revision))) return;
            int id = navigation, rev = revision;
            if (prefetching == id) return;
            prefetching = id;
            double following = current.End;
            await renderGate.WaitAsync();
            try
            {
                if (closed || revision != rev || navigation != id || !playing || candidateMode) return;
                var result = await backend.Request("preview",Values.Fields("position",following,"seconds",ChunkSeconds));
                // The foreground request may already be waiting at this boundary.
                if (!closed && revision == rev && !candidateMode
                    && (int)Values.Num(result,"revision",rev) == rev) next = new PreviewPart(result,rev);
            }
            catch (Exception ex)
            {
                if (!closed && revision == rev && navigation == id)
                    Status("다음 구간은 재생 위치에서 다시 불러옵니다. " + ex.Message);
            }
            finally { renderGate.Release(); }
        }

        private void UpdatePlayback()
        {
            if (!hasFrame || !playing || current == null || seekDelay.IsEnabled) return;
            double offset = Math.Max(0, player.Position.TotalSeconds);
            if (!candidateMode)
            {
                position = Clamp(current.Start + offset);
                SetClock(); DrawHead(); RevealPlayhead(true);
            }
            else El<TextBlock>("Clock").Text = Values.Time(offset) + " / " + Values.Time(current.End-current.Start);
            if (offset >= current.End-current.Start) EndPart();
        }

        private void EndPart()
        {
            if (closed || current == null || !playing) return;
            if (candidateMode)
            {
                player.Pause(); playing = false; UpdateButtons(); return;
            }
            double at = current.End;
            if (at < duration-0.04) Seek(at, true);
            else
            {
                player.Pause(); playing = false; position = duration;
                SetClock(); DrawHead(); UpdateButtons();
            }
        }

        private void SetClock()
        {
            syncSlider = true;
            try { scrub.Maximum = Math.Max(0.001,duration); scrub.Value = Clamp(position); }
            finally { syncSlider = false; }
            if (!candidateMode) El<TextBlock>("Clock").Text = TimeDetail(position) + " / " + TimeDetail(duration);
        }

        private static string TimeDetail(double time)
        {
            long hundredths = (long)Math.Floor(Math.Max(0, time) * 100 + .000001);
            return Values.Time(hundredths / 100L) + "." + (hundredths % 100).ToString("00", CultureInfo.InvariantCulture);
        }

        private void Notice(string text)
        {
            El<TextBlock>("PreviewNoticeText").Text = text;
            El<Border>("PreviewNotice").Visibility = text.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
        }

        private void Status(string text)
        {
            var status = El<TextBlock>("Status");
            status.Text = text.Replace("\r"," ").Replace("\n"," "); status.ToolTip = text;
        }

        private void UpdateButtons()
        {
            bool editable = ready && !busy;
            El<Button>("FilesButton").IsEnabled = editable;
            El<Button>("ImportButton").IsEnabled = editable;
            El<Button>("SaveButton").IsEnabled = editable && (duration > 0 || dirty || savedPath.Length > 0);
            El<Button>("ExportButton").IsEnabled = editable && duration > 0;
            El<Button>("StartButton").IsEnabled = editable && duration > 0;
            El<Button>("RedoButton").IsEnabled = editable && canRedo;
            foreach (string tool in ToolButtonIds) El<Button>(tool).IsEnabled = editable;
            El<Button>("PlayButton").IsEnabled = editable && duration > 0;
            El<Button>("SplitButton").IsEnabled = editable && !candidateMode && scenes.Any()
                && position > 0.001 && position < duration-0.001;
            bool marking = editable && !candidateMode && duration > 0;
            El<Button>("MarkInButton").IsEnabled = marking;
            El<Button>("MarkOutButton").IsEnabled = marking;
            El<Button>("DeleteRangeButton").IsEnabled = marking && HasRange();
            UpdateZoomButtons();
            El<Button>("UndoButton").IsEnabled = editable && canUndo;
            El<Button>("SendButton").IsEnabled = editable && !string.IsNullOrWhiteSpace(input.Text);
            El<Button>("WorshipButton").IsEnabled = !busy;
            El<WrapPanel>("PresetButtons").IsEnabled = editable;
            El<Button>("PresetSend").IsEnabled = editable && PresetReady();
            if (candidatePanel != null) candidatePanel.IsEnabled = editable;
            scrub.IsEnabled = editable && duration > 0;
            El<TextBlock>("PlayText").Text = playing ? "일시 정지" : "재생";
            El<System.Windows.Shapes.Path>("PlayIcon").Data = Geometry.Parse(playing ? "M 1,1 L 5,1 L 5,13 L 1,13 Z M 8,1 L 12,1 L 12,13 L 8,13 Z" : "M 2,1 L 13,7 L 2,13 Z");
            AutomationProperties.SetName(El<Button>("PlayButton"), playing ? "일시 정지" : "재생");
            RefreshManualTools();
        }

        private const double RulerHeight = 25, LaneHeight = 30;
        private Polygon headFlag;
        private readonly Dictionary<string, ImageSource> thumbnails = new Dictionary<string, ImageSource>(StringComparer.OrdinalIgnoreCase);
        private TrackDrag trackDrag;
        private const double MaxPixelsPerSecond = 300, ZoomButtonStep = 1.5, MinRangeSeconds = .04, SnapPixels = 7, EdgeReach = 6;
        private double pixelsPerSecond, viewStart, markIn = double.NaN, markOut = double.NaN;
        private bool syncTimeScroll;
        private RangeDrag rangeDrag;
        private Rectangle rangeShade;
        private Line markInLine, markOutLine;
        private Border rangeTag;

        private sealed class TrackLane
        {
            public readonly string Kind, Name, Palette, Icon;
            public readonly List<Data> Items;
            public TrackLane(string kind, string name, string palette, string icon, List<Data> items)
            {
                Kind = kind; Name = name; Palette = palette; Icon = icon; Items = items;
            }
        }

        private sealed class TrackDrag
        {
            public Button Piece;
            public TrackLane Lane;
            public Data Item;
            public int Index, Revision;
            public double DownX, At, End, Top;
            public string Edge;
            public bool Moving;
            public Border Ghost;
            public TextBlock Tip;
            public List<double> Guides;
        }

        private sealed class TrackEdit
        {
            public Data Operation;
            public double At, End;
            public string Label;
        }

        private sealed class RangeDrag
        {
            public double Anchor, DownX, OldIn, OldOut;
            public bool Moving;
            public List<double> Guides;
        }

        private static double TrackStart(Data item) { return Values.Num(item, "at", 0); }
        private static double TrackEnd(Data item) { return Values.Num(item, "end", TrackStart(item) + Values.Num(item, "duration", 0)); }

        private List<TrackLane> TimelineLanes()
        {
            var lanes = new List<TrackLane> { new TrackLane("scene","화면","Video","IconMedia",scenes) };
            AddTimedLanes(lanes, "music", "음악", "Audio", "IconMusic", music, true);
            AddTimedLanes(lanes, "caption", "자막", "Caption", "IconLyrics", captions, true);
            var titles = Values.Rows(project,"titles");
            foreach (int number in new int[] { 1, 2 })
                AddTimedLanes(lanes, "title", "제목 " + number, "Title", "IconTitles",
                    titles.Where(item => (int)Values.Num(item,"track",1) == number).ToList(), false);
            AddTimedLanes(lanes, "effect", "효과", "Effect", "IconEffects", Values.Rows(project,"effects"), false);
            return lanes;
        }

        // Give overlapping material its own row so that each clip remains reachable.
        private static void AddTimedLanes(List<TrackLane> lanes, string kind, string name, string palette,
                                          string icon, List<Data> items, bool includeEmpty)
        {
            var rows = new List<List<Data>>();
            foreach (var item in items.OrderBy(TrackStart))
            {
                var row = rows.FirstOrDefault(r => TrackEnd(r[r.Count-1]) <= TrackStart(item) + .0001);
                if (row == null) { row = new List<Data>(); rows.Add(row); }
                row.Add(item);
            }
            if (includeEmpty && rows.Count == 0) rows.Add(new List<Data>());
            for (int i = 0; i < rows.Count; i++)
                lanes.Add(new TrackLane(kind, i == 0 ? name : name + " · " + (i+1), palette, icon, rows[i]));
        }

        private void DrawTracks()
        {
            if (closed || tracks == null || tracks.ActualWidth < 1 || trackDrag != null) return;
            double width = tracks.ActualWidth;
            ClampView();
            var focus = Keyboard.FocusedElement as Button;
            object focusItem = focus != null && tracks.IsKeyboardFocusWithin ? focus.DataContext : null;
            var lanes = TimelineLanes();
            tracks.Children.Clear();
            El<StackPanel>("TrackLabels").Children.Clear();
            tracks.Height = RulerHeight + LaneHeight * lanes.Count + 1;
            DrawRuler(width);
            for (int i = 0; i < lanes.Count; i++) DrawLane(width, i, lanes[i]);
            DrawRange();
            playhead = new Line { Y1 = 9, Y2 = tracks.Height, Stroke = Theme("Accent"), StrokeThickness = 1.5,
                IsHitTestVisible = false, SnapsToDevicePixels = true };
            headFlag = new Polygon { Fill = Theme("Accent"), IsHitTestVisible = false,
                Points = new PointCollection { new Point(0,0), new Point(10,0), new Point(10,5), new Point(5,10), new Point(0,5) } };
            Panel.SetZIndex(playhead,6); Panel.SetZIndex(headFlag,7);
            tracks.Children.Add(playhead); tracks.Children.Add(headFlag);
            DrawHead();
            UpdateTimeScroll();
            var restored = focusItem == null ? null
                : tracks.Children.OfType<Button>().FirstOrDefault(b => ReferenceEquals(b.DataContext, focusItem));
            if (restored != null) restored.Focus();
            El<TextBlock>("TrackCount").Text = "장면 " + scenes.Count + "개";
        }

        private void DrawRuler(double width)
        {
            if (duration <= 0) return;
            double scale = TimeScale();
            double target = width / scale / Math.Max(1, Math.Floor(width / 86));
            var steps = new double[] { .1, .2, .5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400 };
            double major = steps.FirstOrDefault(s => s >= target);
            if (major == 0) major = 3600 * Math.Ceiling(target / 3600);
            double minor = major / (major * scale >= 95 ? 5 : 2);
            double right = -1, last = Math.Min(duration, XToTime(width));
            int subdivisions = (int)Math.Round(major / minor);
            for (long i = (long)Math.Floor(viewStart / minor); i * minor <= last + .00001; i++)
            {
                double at = i * minor, x = Math.Min(width - 1, Math.Round(TimeToX(at)));
                if (x < 0) continue;
                bool numbered = i % subdivisions == 0;
                AddTrackLine(x, numbered ? 18 : 21, x, RulerHeight, "LineStrong", 0);
                if (!numbered || x < right) continue;
                string label = major < 1 ? TimeDetail(at) : Values.Time(at);
                var tick = new TextBlock { Text = label, FontSize = 11, FontFamily = (FontFamily)Window.FindResource("FontMono"),
                    Foreground = Theme("Muted"), IsHitTestVisible = false };
                tick.Measure(new Size(double.PositiveInfinity, 18));
                if (x + tick.DesiredSize.Width > width) continue;
                Canvas.SetLeft(tick,x + 2); Canvas.SetTop(tick,1); tracks.Children.Add(tick);
                AddTrackLine(x, RulerHeight, x, tracks.Height, "Line", 0);
                right = x + tick.DesiredSize.Width + 12;
            }
        }

        private void AddTrackLine(double x1, double y1, double x2, double y2, string brush, int depth)
        {
            var line = new Line { X1 = x1, X2 = x2, Y1 = y1, Y2 = y2, Stroke = Theme(brush),
                StrokeThickness = 1, SnapsToDevicePixels = true, IsHitTestVisible = false };
            Panel.SetZIndex(line,depth); tracks.Children.Add(line);
        }

        private System.Windows.Shapes.Path LaneIcon(TrackLane lane, double size)
        {
            return new System.Windows.Shapes.Path { Data = (Geometry)Window.FindResource(lane.Icon),
                Width = size, Height = size, Stretch = Stretch.Uniform, StrokeThickness = 1.4,
                StrokeLineJoin = PenLineJoin.Round, Stroke = Theme(lane.Palette + "Edge"), VerticalAlignment = VerticalAlignment.Center };
        }

        private void DrawLane(double width, int row, TrackLane lane)
        {
            double top = RulerHeight + row * LaneHeight;
            var caption = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(9,0,1,0) };
            caption.Children.Add(LaneIcon(lane,13));
            caption.Children.Add(new TextBlock { Text = lane.Name, Foreground = Theme("Ink"), FontSize = 12,
                Margin = new Thickness(5,0,0,0), VerticalAlignment = VerticalAlignment.Center, TextTrimming = TextTrimming.CharacterEllipsis });
            El<StackPanel>("TrackLabels").Children.Add(new Border { Height = LaneHeight, BorderBrush = Theme("Line"),
                BorderThickness = new Thickness(0,0,0,1), Child = caption });
            AddTrackLine(0,top,width,top,"Line",0);
            if (duration <= 0) return;
            double scale = TimeScale(), first = viewStart, last = XToTime(width);
            for (int i = 0; i < lane.Items.Count; i++)
            {
                Data item = lane.Items[i];
                double at = TrackStart(item), end = TrackEnd(item);
                if (end <= at || end < first || at > last) continue;
                double left = TimeToX(at), itemWidth = Math.Max(1,(end-at) * scale - 1);
                double hidden = Math.Max(0,-left), shown = itemWidth - hidden;
                string id = Values.Str(item,"id"), shortName = TrackName(lane,item);
                bool chosen = lane.Kind == "scene" && id.Length > 0 && selected == id;
                string detail = shortName + "   " + TimeDetail(at) + " – " + TimeDetail(end);
                var piece = new Button { Width = itemWidth, Height = LaneHeight - 5, Style = (Style)Window.FindResource("TrackPiece"),
                    Background = Theme(lane.Palette + "Clip"), Foreground = Theme("Ink"), BorderBrush = Theme(chosen ? "Accent" : lane.Palette + "Edge"),
                    BorderThickness = chosen ? new Thickness(1.6) : new Thickness(1,1,0,0), IsTabStop = itemWidth >= 4,
                    ToolTip = detail + "\n" + (lane.Kind == "scene" ? "가운데를 끌어 순서 변경 · 양끝을 끌어 길이 조절" : "가운데를 끌어 이동 · 양끝을 끌어 길이 조절") };
                if (shown > 15) piece.Content = PieceContent(lane,item,shortName,shown,hidden);
                AutomationProperties.SetName(piece,lane.Name + " " + detail);
                int index = lane.Kind == "caption" ? captions.IndexOf(item) : i;
                BindTrackPiece(piece,lane,item,index,top+2);
                Canvas.SetLeft(piece,left); Canvas.SetTop(piece,top+2); Panel.SetZIndex(piece,2);
                tracks.Children.Add(piece);
                // A diagonal is drawn only across an actual transition overlap.
                if (lane.Kind == "scene" && i > 0 && TrackEnd(lane.Items[i-1]) > at)
                    AddTrackLine(TimeToX(at),top+LaneHeight-4,TimeToX(Math.Min(end,TrackEnd(lane.Items[i-1]))),top+3,"VideoEdge",3);
            }
        }

        private static string TrackName(TrackLane lane, Data item)
        {
            if (lane.Kind == "effect")
            {
                string kind = Values.Str(item,"kind");
                string path = Values.Str(item,"path");
                if (kind == "overlay") return path.Length == 0 ? "오버레이" : FilePath.GetFileName(path);
                if (kind == "spectrum") return "음악 스펙트럼";
                return Values.Str(item,"style") == "particles" ? "빛 입자" : "빛 번짐";
            }
            string name = Values.Str(item,lane.Kind == "title" || lane.Kind == "caption" ? "text" : "name");
            return name.Length == 0 ? lane.Name : name;
        }

        private FrameworkElement PieceContent(TrackLane lane, Data item, string name, double width, double hidden)
        {
            var parts = new DockPanel { LastChildFill = true, ClipToBounds = true, Margin = new Thickness(4 + hidden,0,3,0) };
            if (width >= 64 && lane.Kind == "scene" && Values.Str(item,"kind") == "image")
            {
                var source = TrackThumbnail(Values.Str(item,"path"));
                if (source != null)
                    parts.Children.Add(new Image { Source = source, Width = 31, Height = 18, Stretch = Stretch.UniformToFill,
                        ClipToBounds = true, Margin = new Thickness(0,0,5,0), VerticalAlignment = VerticalAlignment.Center });
            }
            if (width >= 80 && parts.Children.Count == 0 && (lane.Kind == "scene" || lane.Kind == "music"))
            {
                var icon = LaneIcon(lane,12); icon.Margin = new Thickness(0,0,5,0); parts.Children.Add(icon);
            }
            if (width >= 180 && lane.Kind == "music")
            {
                var gain = new TextBlock { Text = Math.Round(100 * Values.Num(item,"volume",1)) + "%", FontSize = 11,
                    FontFamily = (FontFamily)Window.FindResource("FontMono"), Foreground = Theme("AudioEdge"),
                    VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(5,0,1,0) };
                DockPanel.SetDock(gain,Dock.Right); parts.Children.Add(gain);
            }
            parts.Children.Add(new TextBlock { Text = name.Replace('\r',' ').Replace('\n',' '), VerticalAlignment = VerticalAlignment.Center,
                TextTrimming = TextTrimming.CharacterEllipsis, Foreground = Theme("Ink"), FontSize = 12 });
            return parts;
        }

        private ImageSource TrackThumbnail(string path)
        {
            if (path.Length == 0) return null;
            ImageSource saved;
            if (thumbnails.TryGetValue(path,out saved)) return saved;
            try
            {
                using (var input = new FileStream(path,FileMode.Open,FileAccess.Read,FileShare.ReadWrite | FileShare.Delete))
                {
                    var image = new System.Windows.Media.Imaging.BitmapImage();
                    image.BeginInit(); image.CacheOption = System.Windows.Media.Imaging.BitmapCacheOption.OnLoad;
                    image.DecodePixelWidth = 72; image.StreamSource = input; image.EndInit(); image.Freeze();
                    saved = image;
                }
            }
            catch (IOException) { saved = null; }
            catch (UnauthorizedAccessException) { saved = null; }
            catch (NotSupportedException) { saved = null; }
            catch (FormatException) { saved = null; }
            catch (ArgumentException) { saved = null; }
            catch (System.Runtime.InteropServices.COMException) { saved = null; }
            if (thumbnails.Count >= 96) thumbnails.Clear();
            thumbnails[path] = saved;
            return saved;
        }

        private void DrawHead()
        {
            if (playhead == null) return;
            double width = tracks.ActualWidth, x = TimeToX(position);
            bool show = duration > 0 && width > 1 && x >= -.75 && x <= width + .75;
            playhead.Visibility = headFlag.Visibility = show ? Visibility.Visible : Visibility.Collapsed;
            if (!show) return;
            x = Math.Max(.75,Math.Min(width-.75,x));
            playhead.X1 = x; playhead.X2 = x;
            Canvas.SetLeft(headFlag,x-5); Canvas.SetTop(headFlag,0);
        }

        private static string DragEdge(Button piece, double localX)
        {
            if (piece.ActualWidth >= 18)
            {
                double handle = Math.Min(6, piece.ActualWidth / 4);
                if (localX <= handle) return "left";
                if (localX >= piece.ActualWidth - handle) return "right";
            }
            return "body";
        }

        private void SelectPiece(TrackLane lane, Data item)
        {
            if (busy) return;
            string id = lane.Kind == "scene" ? Values.Str(item,"id") : "";
            bool changed = selected != id;
            selected = id;
            ClearRange();
            if (changed)
            {
                DrawTracks();
                var replacement = tracks.Children.OfType<Button>().FirstOrDefault(b => ReferenceEquals(b.DataContext,item));
                if (replacement != null) replacement.Focus();
            }
            Seek(TrackStart(item),false);
        }

        private void BindTrackPiece(Button piece, TrackLane lane, Data item, int index, double top)
        {
            piece.DataContext = item;
            if (lane.Kind == "scene") piece.Tag = Values.Str(item,"id");
            piece.Click += (s,e) => { e.Handled = true; SelectPiece(lane,item); };
            piece.PreviewMouseLeftButtonDown += (s,e) =>
            {
                if (busy || !ready || trackDrag != null) return;
                var drag = new TrackDrag { Piece = piece, Lane = lane, Item = item, Index = index, Revision = revision,
                    Top = top, At = TrackStart(item), End = TrackEnd(item), DownX = e.GetPosition(tracks).X,
                    Edge = DragEdge(piece,e.GetPosition(piece).X) };
                piece.Focus();
                if (piece.CaptureMouse()) { trackDrag = drag; e.Handled = true; }
            };
            piece.PreviewMouseMove += (s,e) =>
            {
                if (trackDrag == null)
                {
                    piece.Cursor = DragEdge(piece,e.GetPosition(piece).X) == "body" ? Cursors.Hand : Cursors.SizeWE;
                    return;
                }
                var drag = trackDrag;
                if (drag.Piece != piece) return;
                double x = e.GetPosition(tracks).X;
                if (!drag.Moving && Math.Abs(x-drag.DownX) < SystemParameters.MinimumHorizontalDragDistance) return;
                if (!drag.Moving) BeginTrackDrag(drag);
                var edit = PlanTrackEdit(drag,x);
                DrawDragHint(drag,edit);
                e.Handled = true;
            };
            piece.PreviewMouseLeftButtonUp += async (s,e) =>
            {
                var drag = trackDrag;
                if (drag == null || drag.Piece != piece) return;
                e.Handled = true;
                double x = e.GetPosition(tracks).X;
                var edit = drag.Moving ? PlanTrackEdit(drag,x) : null;
                EndTrackDrag(drag);
                if (busy || drag.Revision != revision) { DrawTracks(); return; }
                if (!drag.Moving) { SelectPiece(lane,item); return; }
                if (edit == null || edit.Operation == null) return;
                if (lane.Kind == "scene") selected = Values.Str(item,"id");
                await Work("edit",Values.Fields("operations",new[] { edit.Operation },"position",position,"revision",drag.Revision),false);
            };
            piece.LostMouseCapture += (s,e) =>
            {
                if (trackDrag != null && trackDrag.Piece == piece) EndTrackDrag(trackDrag);
            };
            piece.PreviewKeyDown += (s,e) =>
            {
                if (e.Key == Key.Escape && trackDrag != null)
                {
                    EndTrackDrag(trackDrag); e.Handled = true;
                }
            };
        }

        private void BeginTrackDrag(TrackDrag drag)
        {
            PauseHere();
            drag.Moving = true;
            drag.Guides = TimelineGuides(drag.Item);
            drag.Ghost = new Border { Height = LaneHeight - 5, BorderBrush = Theme("Accent"), BorderThickness = new Thickness(2),
                IsHitTestVisible = false, Background = Brushes.Transparent };
            drag.Tip = new TextBlock { Foreground = Theme("AccentInk"), Background = Theme("Accent"),
                FontSize = 11, FontWeight = FontWeights.SemiBold, Padding = new Thickness(4,1,4,1), IsHitTestVisible = false };
            Panel.SetZIndex(drag.Ghost,8); Panel.SetZIndex(drag.Tip,9);
            tracks.Children.Add(drag.Ghost); tracks.Children.Add(drag.Tip);
            drag.Piece.Opacity = .66;
        }

        private void EndTrackDrag(TrackDrag drag)
        {
            trackDrag = null;
            if (drag.Ghost != null) tracks.Children.Remove(drag.Ghost);
            if (drag.Tip != null) tracks.Children.Remove(drag.Tip);
            if (drag.Piece.IsMouseCaptured) drag.Piece.ReleaseMouseCapture();
            drag.Piece.Opacity = 1;
        }

        private double SnapShift(TrackDrag drag, params double[] edges)
        {
            double distance = SnapPixels / TimeScale(), shift = 0;
            foreach (double anchor in drag.Guides)
                foreach (double edge in edges)
                {
                    double delta = anchor - edge;
                    if (Math.Abs(delta) < distance) { distance = Math.Abs(delta); shift = delta; }
                }
            return shift;
        }

        private static double RoundTime(double span) { return Math.Round(span,4); }

        private TrackEdit PlanTrackEdit(TrackDrag drag, double pointerX)
        {
            double delta = (pointerX - drag.DownX) / TimeScale(), pointer = XToTime(pointerX);
            string kind = drag.Lane.Kind, id = Values.Str(drag.Item,"id");
            if (kind == "scene" && drag.Edge == "body")
            {
                var others = scenes.Where(s => !ReferenceEquals(s,drag.Item)).ToList();
                int slot = others.Count(s => (TrackStart(s) + TrackEnd(s)) / 2 <= pointer);
                double edge = slot < others.Count ? TrackStart(others[slot]) : (others.Count == 0 ? 0 : TrackEnd(others[others.Count-1]));
                return new TrackEdit { At = edge, End = edge, Label = (slot+1) + "번째 장면",
                    Operation = slot == drag.Index ? null : Values.Fields("op","move_clip","clip",id,"to",slot+1) };
            }
            double length = drag.End - drag.At, minimum = Math.Min(.04,length);
            double start = drag.At, end = drag.End, source = Values.Num(drag.Item,"start",0);
            bool asset = kind == "scene" || kind == "music", still = Values.Str(drag.Item,"kind") == "image";
            bool moving = drag.Edge == "body";
            if (moving)
            {
                start = Math.Max(0,start + delta + SnapShift(drag,start+delta,end+delta)); end = start + length;
            }
            else if (drag.Edge == "left")
            {
                double lower = asset && !still ? Math.Max(0,start-source) : 0;
                start = Math.Max(lower, Math.Min(end-minimum,start+delta+SnapShift(drag,start+delta)));
            }
            else
            {
                double upper = asset && !still ? start + Values.Num(drag.Item,"source_duration",double.PositiveInfinity) - source : double.PositiveInfinity;
                end = Math.Max(start+minimum, Math.Min(upper,end+delta+SnapShift(drag,end+delta)));
            }
            start = RoundTime(start); end = RoundTime(end);
            var edit = new TrackEdit { At = start, End = end, Label = TimeDetail(start) + " – " + TimeDetail(end) };
            if (Math.Abs(start-drag.At) < .0001 && Math.Abs(end-drag.End) < .0001) return edit;
            if (asset)
            {
                var op = Values.Fields("op",kind == "scene" ? "set_clip" : "set_music",kind == "scene" ? "clip" : "music",id);
                if (kind == "music" && (moving || drag.Edge == "left")) op["at"] = start;
                if (!moving)
                {
                    op["duration"] = RoundTime(end-start);
                    if (drag.Edge == "left" && !still) op["start"] = Math.Max(0,RoundTime(source + start - drag.At));
                }
                edit.Operation = op;
            }
            else if (kind == "caption") edit.Operation = Values.Fields("op","edit_caption","caption",drag.Index+1,"at",start,"end",end);
            else edit.Operation = Values.Fields("op",kind == "title" ? "set_title" : "set_effect","id",id,"at",start,"end",end);
            return edit;
        }

        private void DrawDragHint(TrackDrag drag, TrackEdit edit)
        {
            double width = tracks.ActualWidth, left = Math.Min(width-2,TimeToX(edit.At));
            Canvas.SetLeft(drag.Ghost,left); Canvas.SetTop(drag.Ghost,drag.Top);
            drag.Ghost.Width = Math.Max(2,(edit.End-edit.At)*TimeScale());
            drag.Tip.Text = edit.Label;
            drag.Tip.Measure(new Size(double.PositiveInfinity, RulerHeight));
            Canvas.SetLeft(drag.Tip,Math.Max(0,Math.Min(width-drag.Tip.DesiredSize.Width,left)));
            Canvas.SetTop(drag.Tip,0);
        }

        private List<double> TimelineGuides(Data except)
        {
            var guides = new List<double> { 0, position, duration };
            foreach (var lane in TimelineLanes())
                foreach (var other in lane.Items)
                    if (!ReferenceEquals(except,other))
                    {
                        guides.Add(TrackStart(other)); guides.Add(TrackEnd(other));
                    }
            return guides;
        }

        private double FitScale() { return duration > 0 ? Math.Max(1, tracks.ActualWidth) / duration : 1; }
        private double TimeScale() { return Math.Max(FitScale(), pixelsPerSecond); }
        private bool Zoomed() { return duration > 0 && pixelsPerSecond > FitScale() * 1.001; }
        private double VisibleSeconds() { return Math.Max(1, tracks.ActualWidth) / TimeScale(); }
        private double TimeToX(double at) { return (at - viewStart) * TimeScale(); }
        private double XToTime(double x) { return viewStart + x / TimeScale(); }

        private void ClampView()
        {
            viewStart = Zoomed() ? Math.Max(0, Math.Min(viewStart, duration - VisibleSeconds())) : 0;
        }

        private void UpdateTimeScroll()
        {
            double visible = VisibleSeconds();
            syncTimeScroll = true;
            try
            {
                timeScroll.Maximum = Zoomed() ? Math.Max(0, duration - visible) : 0;
                timeScroll.ViewportSize = visible;
                timeScroll.LargeChange = visible * .9;
                timeScroll.SmallChange = visible / 10;
                timeScroll.Value = viewStart;
            }
            finally { syncTimeScroll = false; }
            timeScroll.IsEnabled = timeScroll.Maximum > 0;
            UpdateZoomButtons();
        }

        private void UpdateZoomButtons()
        {
            bool media = duration > 0 && tracks.ActualWidth >= 1;
            El<Button>("ZoomInButton").IsEnabled = media && TimeScale() < Math.Max(FitScale(), MaxPixelsPerSecond) * .999;
            El<Button>("ZoomOutButton").IsEnabled = media && Zoomed();
            El<Button>("ZoomFitButton").IsEnabled = media && Zoomed();
        }

        private void ZoomAt(double factor, double anchorX)
        {
            if (duration <= 0 || tracks.ActualWidth < 1 || trackDrag != null || rangeDrag != null) return;
            double anchor = XToTime(anchorX), fit = FitScale();
            double scale = Math.Min(Math.Max(fit, MaxPixelsPerSecond), TimeScale() * factor);
            pixelsPerSecond = scale > fit * 1.001 ? scale : 0;
            viewStart = anchor - anchorX / TimeScale();
            DrawTracks();
        }

        private void ZoomStep(double factor)
        {
            double x = TimeToX(position);
            ZoomAt(factor, x >= 0 && x <= tracks.ActualWidth ? x : tracks.ActualWidth / 2);
        }

        private void FitTimeline()
        {
            if (trackDrag != null || rangeDrag != null) return;
            pixelsPerSecond = 0; viewStart = 0;
            DrawTracks();
        }

        private void ScrollTimeline(double start)
        {
            if (!Zoomed() || trackDrag != null || rangeDrag != null) return;
            double before = viewStart;
            viewStart = start;
            ClampView();
            if (Math.Abs(viewStart - before) > 1e-9) DrawTracks();
        }

        private void OnTimelineWheel(MouseWheelEventArgs e)
        {
            if (duration <= 0) return;
            if ((Keyboard.Modifiers & ModifierKeys.Control) != 0)
            {
                e.Handled = true;
                ZoomAt(Math.Pow(1.25, e.Delta / 120.0), Math.Max(0, Math.Min(tracks.ActualWidth, e.GetPosition(tracks).X)));
            }
            else if (Zoomed() && ((Keyboard.Modifiers & ModifierKeys.Shift) != 0 || trackScroll.ScrollableHeight < 1))
            {
                e.Handled = true;
                ScrollTimeline(viewStart - e.Delta / 120.0 * VisibleSeconds() / 8);
            }
        }

        private void RevealPlayhead(bool playback)
        {
            if (!Zoomed() || trackDrag != null || rangeDrag != null) return;
            double visible = VisibleSeconds();
            if (position >= viewStart && position <= viewStart + visible * (playback ? .95 : 1)) return;
            double before = viewStart;
            viewStart = position - visible * (playback ? .05 : .5);
            ClampView();
            if (Math.Abs(viewStart - before) > 1e-9) DrawTracks();
        }

        private bool HasMark() { return !double.IsNaN(markIn) || !double.IsNaN(markOut); }
        private bool HasRange() { return !double.IsNaN(markIn) && !double.IsNaN(markOut) && markOut - markIn >= MinRangeSeconds; }

        private double PlayheadTime()
        {
            return playing && hasFrame && current != null && !candidateMode ? Clamp(current.Start + player.Position.TotalSeconds) : position;
        }

        private void MarkRange(bool start)
        {
            if (!ready || duration <= 0 || candidateMode) return;
            double at = RoundTime(PlayheadTime());
            if (start)
            {
                markIn = at;
                if (!double.IsNaN(markOut) && markOut - markIn < MinRangeSeconds) markOut = double.NaN;
            }
            else
            {
                markOut = at;
                if (!double.IsNaN(markIn) && markOut - markIn < MinRangeSeconds) markIn = double.NaN;
            }
            PlaceRange(); UpdateButtons(); ShowRangeStatus();
        }

        private void ClearRange()
        {
            if (!HasMark()) return;
            markIn = markOut = double.NaN;
            PlaceRange(); UpdateButtons();
            Status("구간 선택을 풀었습니다.");
        }

        private static string SecondsText(double span)
        {
            return span.ToString("0.##", CultureInfo.InvariantCulture);
        }

        private void ShowRangeStatus()
        {
            if (HasRange())
                Status("지울 구간: " + TimeDetail(markIn) + " – " + TimeDetail(markOut) + " (" + SecondsText(markOut - markIn)
                    + "초). [구간 삭제]나 Delete 키로 지웁니다. Esc 키를 누르면 선택을 풉니다.");
            else if (!double.IsNaN(markIn))
                Status("구간 시작: " + TimeDetail(markIn) + ". 끝 위치로 이동한 뒤 [여기까지]를 누르세요.");
            else if (!double.IsNaN(markOut))
                Status("구간 끝: " + TimeDetail(markOut) + ". 시작 위치로 이동한 뒤 [여기부터]를 누르세요.");
        }

        private async Task DeleteRange()
        {
            if (busy || !ready || candidateMode || !HasRange()) return;
            double start = Math.Max(0, RoundTime(markIn)), end = Math.Min(duration, RoundTime(markOut)), before = duration;
            PauseHere();
            position = start; SetClock(); DrawHead();
            var result = await Work("edit", Values.Fields("operations",
                new[] { Values.Fields("op", "delete_range", "start", start, "end", end) },
                "revision", revision, "position", start), false);
            if (closed) return;
            if (result == null) { if (duration > 0) Seek(position, false); return; }
            Status("선택한 구간 " + SecondsText(RoundTime(before - duration)) + "초를 지웠습니다. 되돌리려면 [되돌리기]를 누르세요.");
        }

        private double SnapTime(double at, List<double> guides)
        {
            double reach = SnapPixels / TimeScale(), snapped = at;
            foreach (double guide in guides)
                if (Math.Abs(guide - at) < reach) { reach = Math.Abs(guide - at); snapped = guide; }
            return snapped;
        }

        private double? RangeAnchorNear(double x)
        {
            bool hasIn = !double.IsNaN(markIn), hasOut = !double.IsNaN(markOut);
            if (hasIn && Math.Abs(x - TimeToX(markIn)) <= EdgeReach) return hasOut ? markOut : markIn;
            if (hasOut && Math.Abs(x - TimeToX(markOut)) <= EdgeReach) return hasIn ? markIn : markOut;
            return null;
        }

        private void BeginRangeDrag(double x)
        {
            if (trackDrag != null || rangeDrag != null) return;
            double at = Clamp(XToTime(x));
            double? edge = RangeAnchorNear(x);
            var guides = TimelineGuides(null);
            tracks.Focus();
            UserSeek(at, false);
            if (!tracks.CaptureMouse()) return;
            rangeDrag = new RangeDrag { DownX = x, OldIn = markIn, OldOut = markOut, Guides = guides,
                Anchor = edge.HasValue ? edge.Value : SnapTime(at, guides) };
        }

        private void MoveRangeDrag(double x)
        {
            var drag = rangeDrag;
            if (drag == null) return;
            if (!drag.Moving && Math.Abs(x - drag.DownX) < SystemParameters.MinimumHorizontalDragDistance) return;
            drag.Moving = true;
            double at = SnapTime(Clamp(XToTime(x)), drag.Guides);
            markIn = Math.Min(drag.Anchor, at); markOut = Math.Max(drag.Anchor, at);
            PlaceRange();
        }

        private void EndRangeDrag()
        {
            var drag = rangeDrag;
            if (drag == null) return;
            rangeDrag = null;
            tracks.ReleaseMouseCapture();
            if (!drag.Moving) return;
            if (!HasRange()) { markIn = drag.OldIn; markOut = drag.OldOut; PlaceRange(); }
            UpdateButtons(); ShowRangeStatus();
        }

        private void CancelRangeDrag()
        {
            var drag = rangeDrag;
            if (drag == null) return;
            rangeDrag = null;
            markIn = drag.OldIn; markOut = drag.OldOut;
            PlaceRange(); UpdateButtons();
        }

        private void DrawRange()
        {
            rangeShade = new Rectangle { Fill = Theme("Accent"), Opacity = .16, IsHitTestVisible = false };
            markInLine = RangeEdge(); markOutLine = RangeEdge();
            rangeTag = new Border { Background = Theme("Accent"), Padding = new Thickness(4,1,4,1), IsHitTestVisible = false,
                Child = new TextBlock { Foreground = Theme("AccentInk"), FontSize = 11, FontWeight = FontWeights.SemiBold } };
            Panel.SetZIndex(rangeShade,4); Panel.SetZIndex(rangeTag,5);
            tracks.Children.Add(rangeShade); tracks.Children.Add(markInLine); tracks.Children.Add(markOutLine); tracks.Children.Add(rangeTag);
            PlaceRange();
        }

        private Line RangeEdge()
        {
            var edge = new Line { Stroke = Theme("Accent"), StrokeThickness = 1.5, StrokeDashArray = new DoubleCollection { 3, 2 },
                IsHitTestVisible = false, SnapsToDevicePixels = true };
            Panel.SetZIndex(edge,5);
            return edge;
        }

        private void PlaceRange()
        {
            if (rangeShade == null) return;
            bool hasIn = !double.IsNaN(markIn), hasOut = !double.IsNaN(markOut);
            double left = hasIn ? TimeToX(markIn) : 0, right = hasOut ? TimeToX(markOut) : 0;
            rangeShade.Visibility = hasIn && hasOut ? Visibility.Visible : Visibility.Collapsed;
            if (hasIn && hasOut)
            {
                Canvas.SetLeft(rangeShade,left); Canvas.SetTop(rangeShade,0);
                rangeShade.Width = Math.Max(0,right-left); rangeShade.Height = tracks.Height;
            }
            PlaceEdge(markInLine,hasIn,left); PlaceEdge(markOutLine,hasOut,right);
            rangeTag.Visibility = hasIn || hasOut ? Visibility.Visible : Visibility.Collapsed;
            if (!hasIn && !hasOut) return;
            ((TextBlock)rangeTag.Child).Text = hasIn && hasOut
                ? TimeDetail(markIn) + " – " + TimeDetail(markOut) + "  (" + SecondsText(markOut - markIn) + "초)"
                : hasIn ? "시작 " + TimeDetail(markIn) : "끝 " + TimeDetail(markOut);
            rangeTag.Measure(new Size(double.PositiveInfinity, RulerHeight));
            double at = hasIn ? left + 2 : right - rangeTag.DesiredSize.Width - 2;
            Canvas.SetLeft(rangeTag,Math.Max(0,Math.Min(tracks.ActualWidth-rangeTag.DesiredSize.Width,at)));
            Canvas.SetTop(rangeTag,0);
        }

        private void PlaceEdge(Line edge, bool shown, double x)
        {
            edge.Visibility = shown ? Visibility.Visible : Visibility.Collapsed;
            edge.X1 = x; edge.X2 = x; edge.Y1 = 0; edge.Y2 = tracks.Height;
        }

        private void ArrangeTransport()
        {
            var tools = El<StackPanel>("EditTools");
            double need = NaturalWidth(El<StackPanel>("TransportControls")) + NaturalWidth(tools);
            bool wrap = need > El<Grid>("TransportBar").ActualWidth + .5;
            if ((Grid.GetRow(tools) == 1) == wrap) return;
            Grid.SetRow(tools, wrap ? 1 : 0); Grid.SetColumn(tools, wrap ? 0 : 1); Grid.SetColumnSpan(tools, wrap ? 2 : 1);
            tools.Margin = new Thickness(0, wrap ? 4 : 0, 0, 0);
        }

        private static double NaturalWidth(Panel panel)
        {
            return panel.Children.OfType<FrameworkElement>().Sum(child => child.DesiredSize.Width);
        }

        private void RestoreLayout()
        {
            if (!File.Exists(layoutFile)) return;
            Data saved;
            try { saved = new JavaScriptSerializer().DeserializeObject(File.ReadAllText(layoutFile, Encoding.UTF8)) as Data; }
            catch (IOException) { return; }
            catch (UnauthorizedAccessException) { return; }
            catch (ArgumentException) { return; }
            catch (InvalidOperationException) { return; }
            double chat = Values.Num(saved, "chatShare", double.NaN), timeline = Values.Num(saved, "timelineShare", double.NaN);
            if (chat >= .1 && chat <= .7)
            {
                workColumn.Width = new GridLength(1 - chat, GridUnitType.Star);
                chatColumn.Width = new GridLength(chat, GridUnitType.Star);
            }
            if (timeline >= .1 && timeline <= .8)
            {
                previewRow.Height = new GridLength(1 - timeline, GridUnitType.Star);
                timelineRow.Height = new GridLength(timeline, GridUnitType.Star);
                trackScroll.MaxHeight = double.PositiveInfinity;
            }
        }

        private void UnlockTimelineHeight()
        {
            if (timelineRow.Height.IsAuto) timelineRow.Height = new GridLength(timelineRow.ActualHeight);
            trackScroll.MaxHeight = double.PositiveInfinity;
        }

        private void ShareRows()
        {
            Window.UpdateLayout();
            previewRow.Height = new GridLength(previewRow.ActualHeight, GridUnitType.Star);
            timelineRow.Height = new GridLength(timelineRow.ActualHeight, GridUnitType.Star);
        }

        private void SaveLayout()
        {
            double work = workColumn.Width.Value, chat = chatColumn.Width.Value;
            double preview = previewRow.Height.Value, timeline = timelineRow.Height.Value;
            var layout = Values.Fields("chatShare", chat / (work + chat));
            if (timelineRow.Height.IsStar) layout["timelineShare"] = timeline / (preview + timeline);
            string json = new JavaScriptSerializer().Serialize(layout);
            try
            {
                Directory.CreateDirectory(FilePath.GetDirectoryName(layoutFile));
                File.WriteAllText(layoutFile, json, new UTF8Encoding(false));
            }
            catch (IOException ex) { Status("화면 배치를 저장하지 못했습니다. " + ex.Message); }
            catch (UnauthorizedAccessException ex) { Status("화면 배치를 저장하지 못했습니다. " + ex.Message); }
        }
    }
}
