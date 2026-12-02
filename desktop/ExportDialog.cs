using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Markup;
using System.Windows.Shapes;
using System.Windows.Threading;
using Microsoft.Win32;
using Data = System.Collections.Generic.Dictionary<string, object>;
using FilePath = System.IO.Path;

namespace YehyangStudio
{
    internal static class StudioDialog
    {
        internal static void Apply(Window dialog, Window owner)
        {
            dialog.Owner = owner;
            dialog.Icon = owner.Icon;
            dialog.FontFamily = owner.FontFamily;
            dialog.FontSize = owner.FontSize;
            dialog.UseLayoutRounding = true;
            dialog.Resources.MergedDictionaries.Insert(0, owner.Resources);
            using (var source = Assembly.GetExecutingAssembly().GetManifestResourceStream("Editor.DialogStyles.xaml"))
                dialog.Resources.MergedDictionaries.Add((ResourceDictionary)XamlReader.Load(source));
            dialog.SetResourceReference(Control.BackgroundProperty, "Surface");
            dialog.SetResourceReference(Control.ForegroundProperty, "Ink");
            var area = SystemParameters.WorkArea;
            dialog.MinHeight = Math.Min(dialog.MinHeight, area.Height);
            dialog.MinWidth = Math.Min(dialog.MinWidth, area.Width);
            dialog.MaxHeight = area.Height;
            dialog.MaxWidth = area.Width;
        }
    }

    internal sealed class ExportOptionsDialog
    {
        public readonly Window Window;
        public Data Options { get; private set; }
        private static readonly int[] Resolutions = {1080, 720, 540};
        private static readonly string[] Qualities = {"standard", "small", "high"};
        private readonly double duration, playhead;
        private readonly string projectRatio;
        private T Find<T>(string name) where T : FrameworkElement { return (T)Window.FindName(name); }

        public ExportOptionsDialog(Window owner, string name, string ratio, double length, double position,
                                   double? rangeStart, double? rangeEnd)
        {
            duration = length;
            playhead = Math.Min(length, Math.Max(0, position));
            projectRatio = ratio;
            using (var source = Assembly.GetExecutingAssembly().GetManifestResourceStream("Editor.ExportDialog.xaml"))
                Window = (Window)XamlReader.Load(source);
            StudioDialog.Apply(Window, owner);
            Find<TextBlock>("SourceName").Text = name;
            var ratios = Find<ComboBox>("RatioChoice");
            if (ratio == "1:1" || ratio == "4:3")
                ratios.Items.Add(new ComboBoxItem { Content = "프로젝트와 같게   " + ratio });
            ratios.SelectedIndex = ratios.Items.Count > 2 ? 2 : ratio == "9:16" ? 1 : 0;
            Find<ComboBox>("ResolutionChoice").SelectedIndex = 0;
            Find<ComboBox>("QualityChoice").SelectedIndex = 0;
            Find<TextBox>("RangeStart").Text = Seconds(rangeStart ?? 0);
            Find<TextBox>("RangeEnd").Text = Seconds(rangeEnd ?? duration);
            Find<RadioButton>(rangeStart.HasValue ? "UseRange" : "FullRange").IsChecked = true;
            foreach (string id in new[] { "RatioChoice", "ResolutionChoice", "QualityChoice" })
                Find<ComboBox>(id).SelectionChanged += (s, e) => Refresh();
            foreach (string id in new[] { "FullRange", "UseRange" })
                Find<RadioButton>(id).Checked += (s, e) => Refresh();
            foreach (string id in new[] { "RangeStart", "RangeEnd" })
                Find<TextBox>(id).TextChanged += (s, e) => Refresh();
            Find<Button>("NextMinute").IsEnabled = duration - playhead > .00001;
            Find<Button>("NextMinute").Click += (s, e) =>
            {
                Find<TextBox>("RangeStart").Text = Seconds(playhead);
                Find<TextBox>("RangeEnd").Text = Seconds(Math.Min(playhead + 60, duration));
                Find<RadioButton>("UseRange").IsChecked = true;
                Refresh();
            };
            Find<Button>("AcceptExport").Click += (s,e) => { if (Options != null) Window.DialogResult = true; };
            Refresh();
        }

        private static string Seconds(double value) { return value.ToString("0.#########", CultureInfo.InvariantCulture); }

        private static bool ParseTime(string value, out double result)
        {
            return double.TryParse(value.Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out result)
                && !double.IsInfinity(result) && !double.IsNaN(result);
        }

        private void Refresh()
        {
            int ratioIndex = Find<ComboBox>("RatioChoice").SelectedIndex;
            string ratio = ratioIndex == 2 ? projectRatio : ratioIndex == 1 ? "9:16" : "16:9";
            int size = Resolutions[Math.Max(0, Find<ComboBox>("ResolutionChoice").SelectedIndex)];
            string quality = Qualities[Math.Max(0, Find<ComboBox>("QualityChoice").SelectedIndex)];
            int width = ratio == "16:9" ? size*16/9 : ratio == "4:3" ? size*4/3 : size;
            int height = ratio == "9:16" ? size*16/9 : size;
            Find<TextBlock>("OutputSize").Text = width + " × " + height;
            var shape = Find<Rectangle>("OutputShape");
            double scale = Math.Min(46.0/width, 34.0/height);
            shape.Width = width*scale; shape.Height = height*scale;
            bool segment = Find<RadioButton>("UseRange").IsChecked == true;
            Find<Grid>("RangeFields").IsEnabled = segment;
            double start = 0, end = duration;
            string error = "";
            if (segment)
            {
                if (!ParseTime(Find<TextBox>("RangeStart").Text, out start) || !ParseTime(Find<TextBox>("RangeEnd").Text, out end))
                    error = "시작과 끝을 초 단위 숫자로 입력해 주세요.";
                else if (start < 0 || end > duration + .00000001 || end <= start)
                    error = "0초에서 " + Seconds(duration) + "초 사이에서 끝을 시작보다 뒤로 정해 주세요.";
            }
            Options = error.Length == 0 ? Values.Fields("resolution", size, "quality", quality) : null;
            if (Options != null && ratioIndex < 2) Options["ratio"] = ratio;
            if (Options != null && segment) { Options["start"] = start; Options["end"] = Math.Min(end, duration); }
            Find<Button>("AcceptExport").IsEnabled = Options != null;
            Find<TextBlock>("Validation").Text = error;
            Find<TextBlock>("OutputFormat").Text = "MP4  /  30 fps" + (error.Length == 0 ? "  /  " + Seconds(Math.Round(end-start, 2)) + "초" : "");
        }
    }

    internal sealed class ExportReport
    {
        private readonly Window window;
        private readonly ProgressBar bar;
        private readonly TextBlock heading, detail;
        private readonly DispatcherTimer timer;
        private readonly Button folder;
        private readonly string output, progressPath;
        private readonly DateTime started;
        private bool dismissed;

        public ExportReport(Window owner, string path, string session)
        {
            output = path;
            progressPath = FilePath.Combine(session, "export-progress.json");
            started = DateTime.UtcNow;
            window = new Window { Title = "내보내기 상태", Width = 475, SizeToContent = SizeToContent.Height,
                ResizeMode = ResizeMode.NoResize, ShowInTaskbar = false, WindowStartupLocation = WindowStartupLocation.CenterOwner };
            StudioDialog.Apply(window, owner);
            var body = new StackPanel { Margin = new Thickness(20,17,20,16) };
            heading = new TextBlock { Text = "MP4를 만드는 중", FontSize = 19, FontWeight = FontWeights.SemiBold };
            body.Children.Add(heading);
            var name = new TextBlock { Text = FilePath.GetFileName(output), Margin = new Thickness(0,3,0,14), TextWrapping = TextWrapping.Wrap };
            name.SetResourceReference(TextBlock.ForegroundProperty, "Muted"); body.Children.Add(name);
            bar = new ProgressBar { Height = 5, Maximum = 100, IsIndeterminate = true };
            AutomationProperties.SetName(bar, "영상 내보내기 진행률"); body.Children.Add(bar);
            detail = new TextBlock { Text = "출력 파일을 준비하고 있습니다.", Margin = new Thickness(0,8,0,11), TextWrapping = TextWrapping.Wrap };
            body.Children.Add(detail);
            var row = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            folder = new Button { Content = "저장 폴더 열기", Visibility = Visibility.Collapsed, Margin = new Thickness(0,0,6,0) };
            folder.Click += (s,e) =>
            {
                try { Process.Start(new ProcessStartInfo(FilePath.GetDirectoryName(output)) { UseShellExecute = true }); }
                catch (Exception ex) { detail.Text = ex.Message; }
            };
            var close = new Button { Content = "닫기" };
            close.Click += (s,e) => window.Close();
            row.Children.Add(folder); row.Children.Add(close); body.Children.Add(row); window.Content = body;
            timer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(400) };
            timer.Tick += (s,e) => Poll();
            window.Closed += (s,e) => { dismissed = true; timer.Stop(); };
            window.Show(); timer.Start();
        }

        private void Poll()
        {
            try
            {
                if (!File.Exists(progressPath) || File.GetLastWriteTimeUtc(progressPath) < started) return;
                var progress = new JavaScriptSerializer().Deserialize<Data>(File.ReadAllText(progressPath));
                string phase = Values.Str(progress, "phase");
                bar.IsIndeterminate = false;
                bar.Value = Math.Max(0, Math.Min(100, Values.Num(progress, "percent", 0)));
                detail.Text = phase == "finalizing" || phase == "done" ? "MP4 파일을 마무리하고 있습니다."
                    : string.Format("{0:0}%    {1} / {2}", bar.Value, Values.Time(Values.Num(progress, "rendered_seconds", 0)),
                        Values.Time(Values.Num(progress, "total_seconds", 0)));
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }

        public void Finish(Data result, string error)
        {
            timer.Stop();
            if (dismissed) return;
            bar.IsIndeterminate = false;
            if (result == null)
            {
                heading.Text = "영상을 저장하지 못했습니다";
                detail.Text = error;
                bar.Visibility = Visibility.Collapsed;
                return;
            }
            heading.Text = "영상을 저장했습니다"; bar.Value = 100;
            var bytes = Values.Num(result, "size_bytes", 0);
            detail.Text = string.Format(CultureInfo.CurrentCulture, "{0:0.##} MB  /  {1:0.##}초", bytes/1000000.0,
                Values.Num(result, "export_duration", 0)) + Environment.NewLine + output;
            folder.Visibility = Visibility.Visible;
        }
    }

    public sealed partial class Editor
    {
        private Task Export() { return ChooseExport(null, null); }
        private Task ExportRange(double start, double end) { return ChooseExport(start, end); }

        private async Task ChooseExport(double? start, double? end)
        {
            if (busy || closed) return;
            if (duration <= 0) { Post("영상에 넣을 자료를 먼저 추가해 주세요.", false); return; }
            PauseHere(); UpdateButtons();
            var canvas = Values.Get(project, "canvas") as Data;
            string name = savedPath.Length == 0 ? "예배 영상" : FilePath.GetFileNameWithoutExtension(savedPath);
            var dialog = new ExportOptionsDialog(Window, name, Values.Str(canvas, "ratio"), duration, position, start, end);
            if (dialog.Window.ShowDialog() != true) return;
            bool partial = dialog.Options.ContainsKey("start");
            var picker = new SaveFileDialog { Title = "내보낼 MP4 저장", Filter = "MP4 영상 (*.mp4)|*.mp4", DefaultExt = ".mp4",
                FileName = name + (partial ? " 구간" : "") + ".mp4", AddExtension = true, OverwritePrompt = true };
            if (picker.ShowDialog(Window) != true) return;
            var report = new ExportReport(Window, picker.FileName, backend.Session);
            var result = await Work("export", Values.Fields("path", picker.FileName, "options", dialog.Options), false);
            report.Finish(result, El<TextBlock>("Status").Text);
        }
    }
}
