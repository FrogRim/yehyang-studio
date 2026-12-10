using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.CompilerServices;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using Data = System.Collections.Generic.Dictionary<string, object>;
using Forms = System.Windows.Forms;

namespace YehyangStudio
{
    internal sealed class WorshipDialog
    {
        public readonly Window Window;
        private static readonly Regex VideoId = new Regex(@"^[A-Za-z0-9_-]{11}$");
        private readonly Func<Data, Task<Data>> request;
        private readonly string settings;
        private readonly StackPanel list = new StackPanel();
        private readonly TextBox address, title, startMinutes, startSeconds, endMinutes, endSeconds;
        private readonly CheckBox toEnd;
        private readonly ComboBox screenChoice;
        private readonly Forms.Screen[] screens;
        private readonly TextBlock note, nowPlaying;
        private readonly Border playingBar;
        private readonly Button pauseButton, addButton;
        private Action closePlayer;
        private Func<Task> pausePlayer;
        private bool working;

        public WorshipDialog(Window owner, string settings, Func<Data, Task<Data>> request)
        {
            this.request = request;
            this.settings = settings;
            Window = new Window { Title = "예배 영상", Width = 660, Height = 700, MinWidth = 520, MinHeight = 520,
                WindowStartupLocation = WindowStartupLocation.CenterOwner, ShowInTaskbar = false };
            StudioDialog.Apply(Window, owner);

            var head = new StackPanel { Margin = new Thickness(23, 20, 23, 8) };
            head.Children.Add(new TextBlock { Text = "예배 영상", FontWeight = FontWeights.SemiBold, FontSize = 23 });
            head.Children.Add(Muted("유튜브 영상을 내려받지 않고, 유튜브 재생기로 정한 구간만 전체 화면에서 틉니다. "
                + "끝나는 시간이 되면 멈추고 화면이 검게 바뀝니다. 인터넷이 연결되어 있어야 하고, 광고가 나올 수 있습니다.", 3, 6));
            screens = Forms.Screen.AllScreens;
            screenChoice = new ComboBox { Margin = new Thickness(0, 4, 0, 0), HorizontalAlignment = HorizontalAlignment.Left, MinWidth = 260 };
            AutomationProperties.SetName(screenChoice, "재생할 화면");
            var here = Forms.Screen.FromHandle(new WindowInteropHelper(owner).Handle);
            int preferred = -1;
            for (int i = 0; i < screens.Length; i++)
            {
                bool editor = screens[i].DeviceName == here.DeviceName;
                screenChoice.Items.Add((i + 1) + "번 화면" + (editor ? " (편집기가 있는 화면)" : ""));
                if (!editor && preferred < 0) preferred = i;
            }
            screenChoice.SelectedIndex = Math.Max(0, preferred);
            if (screens.Length > 1)
            {
                head.Children.Add(Caption("재생할 화면"));
                head.Children.Add(screenChoice);
            }

            var scroll = new ScrollViewer { VerticalScrollBarVisibility = ScrollBarVisibility.Auto, Margin = new Thickness(23, 4, 23, 8),
                Content = list, Focusable = false };

            nowPlaying = new TextBlock { TextWrapping = TextWrapping.Wrap, VerticalAlignment = VerticalAlignment.Center, FontWeight = FontWeights.SemiBold };
            pauseButton = new Button { Content = "일시 정지", Margin = new Thickness(8, 0, 0, 0) };
            var stop = new Button { Content = "재생 화면 닫기", Margin = new Thickness(6, 0, 0, 0) };
            stop.SetResourceReference(FrameworkElement.StyleProperty, "AccentButton");
            pauseButton.Click += async (s, e) => { if (pausePlayer != null) await pausePlayer(); };
            stop.Click += (s, e) => StopPlayer();
            var bar = new Grid();
            bar.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            bar.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            bar.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            Grid.SetColumn(pauseButton, 1);
            Grid.SetColumn(stop, 2);
            bar.Children.Add(nowPlaying);
            bar.Children.Add(pauseButton);
            bar.Children.Add(stop);
            playingBar = new Border { Child = bar, Padding = new Thickness(12, 8, 12, 8), Margin = new Thickness(23, 0, 23, 8),
                BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(4), Visibility = Visibility.Collapsed };
            playingBar.SetResourceReference(Border.BorderBrushProperty, "Accent");
            playingBar.SetResourceReference(Border.BackgroundProperty, "Field");

            var form = new StackPanel { Margin = new Thickness(23, 6, 23, 10) };
            form.Children.Add(new TextBlock { Text = "새 영상 넣기", FontWeight = FontWeights.SemiBold, FontSize = 15, Margin = new Thickness(0, 0, 0, 4) });
            address = new TextBox { Margin = new Thickness(0, 4, 0, 8) };
            AutomationProperties.SetName(address, "유튜브 주소");
            form.Children.Add(Caption("유튜브 주소"));
            form.Children.Add(address);
            startMinutes = NumberBox(3, "시작 분");
            startSeconds = NumberBox(2, "시작 초");
            endMinutes = NumberBox(3, "끝 분");
            endSeconds = NumberBox(2, "끝 초");
            toEnd = new CheckBox { Content = "영상 끝까지", VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(10, 0, 0, 0) };
            toEnd.Checked += (s, e) => { endMinutes.IsEnabled = endSeconds.IsEnabled = false; };
            toEnd.Unchecked += (s, e) => { endMinutes.IsEnabled = endSeconds.IsEnabled = true; };
            var range = new WrapPanel { Margin = new Thickness(0, 4, 0, 8) };
            foreach (UIElement part in new UIElement[] { startMinutes, Word("분"), startSeconds, Word("초부터"),
                                                         endMinutes, Word("분"), endSeconds, Word("초까지"), toEnd })
                range.Children.Add(part);
            form.Children.Add(Caption("틀 구간 (유튜브 영상의 시간)"));
            form.Children.Add(range);
            title = new TextBox { Margin = new Thickness(0, 4, 0, 8), MaxLength = 100 };
            AutomationProperties.SetName(title, "이름");
            form.Children.Add(Caption("이름 (비워 두면 유튜브 제목)"));
            form.Children.Add(title);
            note = new TextBlock { TextWrapping = TextWrapping.Wrap, VerticalAlignment = VerticalAlignment.Center };
            note.SetResourceReference(TextBlock.ForegroundProperty, "Accent");
            addButton = new Button { Content = "목록에 넣기", IsDefault = true, Margin = new Thickness(10, 0, 0, 0) };
            addButton.SetResourceReference(FrameworkElement.StyleProperty, "AccentButton");
            addButton.Click += async (s, e) => await Add();
            var action = new Grid();
            action.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            action.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            Grid.SetColumn(addButton, 1);
            action.Children.Add(note);
            action.Children.Add(addButton);
            form.Children.Add(action);
            var formBorder = new Border { Child = form, BorderThickness = new Thickness(0, 1, 0, 0) };
            formBorder.SetResourceReference(Border.BorderBrushProperty, "Line");

            var close = new Button { Content = "닫기", IsCancel = true, HorizontalAlignment = HorizontalAlignment.Right };
            var footer = new Border { BorderThickness = new Thickness(0, 1, 0, 0), Padding = new Thickness(20, 12, 20, 12), Child = close };
            footer.SetResourceReference(Border.BackgroundProperty, "WindowBase");
            footer.SetResourceReference(Border.BorderBrushProperty, "Line");

            var layout = new Grid();
            foreach (var height in new[] { GridLength.Auto, new GridLength(1, GridUnitType.Star), GridLength.Auto, GridLength.Auto, GridLength.Auto })
                layout.RowDefinitions.Add(new RowDefinition { Height = height });
            var parts = new UIElement[] { head, scroll, playingBar, formBorder, footer };
            for (int i = 0; i < parts.Length; i++)
            {
                Grid.SetRow(parts[i], i);
                layout.Children.Add(parts[i]);
            }
            Window.Content = layout;
            Window.Loaded += async (s, e) => await Run(Values.Fields("op", "list"));
            Window.Closed += (s, e) => StopPlayer();
        }

        internal static TextBox NumberBox(int digits, string name)
        {
            var box = new TextBox { Width = digits > 2 ? 52 : 44, MaxLength = digits, TextAlignment = TextAlignment.Right,
                VerticalContentAlignment = VerticalAlignment.Center, Padding = new Thickness(5, 4, 5, 4) };
            AutomationProperties.SetName(box, name);
            box.PreviewTextInput += (s, e) => e.Handled = !e.Text.All(char.IsDigit);
            DataObject.AddPastingHandler(box, (s, e) =>
            {
                string text = e.DataObject.GetDataPresent(DataFormats.UnicodeText) ? (string)e.DataObject.GetData(DataFormats.UnicodeText) : "";
                if (string.IsNullOrEmpty(text) || !text.All(char.IsDigit)) e.CancelCommand();
            });
            box.GotKeyboardFocus += (s, e) => box.SelectAll();
            return box;
        }

        internal static double Seconds(TextBox minutes, TextBox seconds)
        {
            return Whole(minutes.Text) * 60 + Whole(seconds.Text);
        }

        private static double Whole(string text)
        {
            int value;
            return int.TryParse(text.Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out value) ? value : 0;
        }

        internal static string WatchAddress(Data row)
        {
            string video = Values.Str(row, "video");
            if (!VideoId.IsMatch(video)) return null;
            return "https://www.youtube.com/watch?v=" + video + "&t=" + (int)Math.Max(0, Values.Num(row, "start", 0)) + "s";
        }

        internal static void OpenOnYouTube(Data row)
        {
            string address = WatchAddress(row);
            if (address != null) Process.Start(new ProcessStartInfo(address) { UseShellExecute = true });
        }

        private static TextBlock Muted(string text, double top, double bottom)
        {
            var block = new TextBlock { Text = text, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, top, 0, bottom) };
            block.SetResourceReference(TextBlock.ForegroundProperty, "Muted");
            return block;
        }

        private static TextBlock Caption(string text)
        {
            var block = new TextBlock { Text = text };
            block.SetResourceReference(FrameworkElement.StyleProperty, "DialogCaption");
            return block;
        }

        private static TextBlock Word(string text)
        {
            return new TextBlock { Text = text, VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(5, 0, 8, 0) };
        }

        private async Task Add()
        {
            if (address.Text.Trim().Length == 0) { note.Text = "유튜브 주소를 붙여 넣어 주세요."; address.Focus(); return; }
            var fields = Values.Fields("op", "add", "url", address.Text.Trim(), "title", title.Text.Trim(),
                "start", Seconds(startMinutes, startSeconds),
                "end", toEnd.IsChecked == true ? null : (object)Seconds(endMinutes, endSeconds));
            if (await Run(fields))
            {
                foreach (var box in new[] { address, title, startMinutes, startSeconds, endMinutes, endSeconds }) box.Clear();
                toEnd.IsChecked = false;
            }
        }

        private async Task<bool> Run(Data fields)
        {
            if (working) return false;
            working = true;
            addButton.IsEnabled = list.IsEnabled = false;
            try
            {
                var result = await request(fields);
                Show(Values.Rows(result, "worship"));
                note.Text = Values.Str(result, "message");
                return true;
            }
            catch (Exception ex)
            {
                note.Text = ex.Message;
                return false;
            }
            finally
            {
                working = false;
                addButton.IsEnabled = list.IsEnabled = true;
            }
        }

        private void Show(List<Data> rows)
        {
            list.Children.Clear();
            if (rows.Count == 0)
                list.Children.Add(Muted("아직 넣은 영상이 없습니다. 아래에 유튜브 주소와 구간을 넣으세요.", 6, 6));
            for (int i = 0; i < rows.Count; i++) list.Children.Add(Row(rows[i], i, rows.Count));
        }

        private UIElement Row(Data row, int index, int count)
        {
            bool blocked = Equals(Values.Get(row, "embeddable"), false);
            var play = new Button { Content = blocked ? "유튜브에서 열기" : "재생", MinWidth = 64, VerticalAlignment = VerticalAlignment.Center };
            play.SetResourceReference(FrameworkElement.StyleProperty, "AccentButton");
            AutomationProperties.SetName(play, Values.Str(row, "title") + " 재생");
            play.Click += (s, e) => Play(row);
            var text = new StackPanel { Margin = new Thickness(12, 0, 8, 0), VerticalAlignment = VerticalAlignment.Center };
            text.Children.Add(new TextBlock { Text = (index + 1) + ". " + Values.Str(row, "title"), FontWeight = FontWeights.SemiBold,
                TextTrimming = TextTrimming.CharacterEllipsis, ToolTip = Values.Str(row, "title") });
            string length = Values.Str(row, "length");
            text.Children.Add(Muted(Values.Str(row, "range") + (length.Length > 0 ? " (" + length + ")" : ""), 2, 0));
            if (blocked)
            {
                var warning = new TextBlock { Text = "앱 안에서 재생할 수 없는 영상입니다. 유튜브 사이트에서 열리고, 끝나는 시간에 멈추지 않습니다.",
                    TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 2, 0, 0) };
                warning.SetResourceReference(TextBlock.ForegroundProperty, "Accent");
                text.Children.Add(warning);
            }
            string id = Values.Str(row, "id");
            var up = Small("위로", index > 0, async () => await Run(Values.Fields("op", "move", "id", id, "step", -1)));
            var down = Small("아래로", index < count - 1, async () => await Run(Values.Fields("op", "move", "id", id, "step", 1)));
            var remove = Small("지우기", true, async () =>
            {
                if (MessageBox.Show(Window, "‘" + Values.Str(row, "title") + "’을 목록에서 지울까요?", "예배 영상",
                        MessageBoxButton.YesNo, MessageBoxImage.Question) == MessageBoxResult.Yes)
                    await Run(Values.Fields("op", "remove", "id", id));
            });
            var grid = new Grid { Margin = new Thickness(0, 0, 0, 6) };
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            grid.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            for (int i = 0; i < 3; i++) grid.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            var cells = new UIElement[] { play, text, up, down, remove };
            for (int i = 0; i < cells.Length; i++)
            {
                Grid.SetColumn(cells[i], i);
                grid.Children.Add(cells[i]);
            }
            var border = new Border { Child = grid, Padding = new Thickness(10, 8, 8, 8), BorderThickness = new Thickness(1), CornerRadius = new CornerRadius(4) };
            border.SetResourceReference(Border.BorderBrushProperty, "Line");
            border.SetResourceReference(Border.BackgroundProperty, "Field");
            return border;
        }

        private static Button Small(string text, bool enabled, Func<Task> click)
        {
            var button = new Button { Content = text, IsEnabled = enabled, Margin = new Thickness(4, 0, 0, 0), VerticalAlignment = VerticalAlignment.Center };
            button.SetResourceReference(FrameworkElement.StyleProperty, "SmallButton");
            button.Click += async (s, e) => await click();
            return button;
        }

        private void Play(Data row)
        {
            if (Equals(Values.Get(row, "embeddable"), false)) { OpenOnYouTube(row); return; }
            string runtime;
            const string missing = "예배 영상 재생에 필요한 파일이 없습니다. 예향Studio를 다시 설치해 주세요.";
            try { runtime = PlayerRuntime(); }
            catch (FileNotFoundException) { note.Text = missing; return; }
            catch (FileLoadException) { note.Text = missing; return; }
            catch (BadImageFormatException) { note.Text = missing; return; }
            catch (DllNotFoundException) { note.Text = missing; return; }
            if (runtime == null)
            {
                if (MessageBox.Show(Window, "이 PC에는 유튜브 재생에 필요한 Microsoft Edge WebView2가 없습니다.\n"
                        + "대신 유튜브 사이트에서 열까요? 끝나는 시간에 저절로 멈추지는 않습니다.", "예배 영상",
                        MessageBoxButton.YesNo, MessageBoxImage.Question) == MessageBoxResult.Yes)
                    OpenOnYouTube(row);
                return;
            }
            StopPlayer();
            StartPlayer(row, screens.Length == 0 ? Forms.Screen.PrimaryScreen.Bounds : screens[Math.Max(0, screenChoice.SelectedIndex)].Bounds);
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private static string PlayerRuntime()
        {
            return WorshipPlayer.RuntimeVersion();
        }

        [MethodImpl(MethodImplOptions.NoInlining)]
        private void StartPlayer(Data row, System.Drawing.Rectangle bounds)
        {
            var player = new WorshipPlayer(row, bounds, settings);
            string name = Values.Str(row, "title");
            player.Changed += kind =>
            {
                if (kind == "playing") { nowPlaying.Text = "재생 중: " + name; pauseButton.Content = "일시 정지"; pauseButton.IsEnabled = true; }
                else if (kind == "paused") { nowPlaying.Text = "일시 정지: " + name; pauseButton.Content = "계속 재생"; }
                else if (kind == "ended") { nowPlaying.Text = "끝났습니다: " + name + ". 재생 화면은 검게 바뀌었습니다."; pauseButton.IsEnabled = false; }
            };
            player.Failed += text => { nowPlaying.Text = text; note.Text = text; pauseButton.IsEnabled = false; };
            player.Closed += () =>
            {
                if (closePlayer != player.Close) return;
                closePlayer = null; pausePlayer = null;
                playingBar.Visibility = Visibility.Collapsed;
            };
            closePlayer = player.Close;
            pausePlayer = player.TogglePause;
            nowPlaying.Text = "여는 중: " + name + " (" + Values.Str(row, "range") + ")";
            pauseButton.Content = "일시 정지";
            pauseButton.IsEnabled = true;
            playingBar.Visibility = Visibility.Visible;
            player.Show();
        }

        private void StopPlayer()
        {
            var close = closePlayer;
            closePlayer = null; pausePlayer = null;
            playingBar.Visibility = Visibility.Collapsed;
            if (close != null) close();
        }
    }
}
