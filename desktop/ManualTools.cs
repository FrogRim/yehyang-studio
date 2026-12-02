using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;

using System.Windows.Media;
using System.Windows.Threading;
using System.Web.Script.Serialization;
using Microsoft.Win32;
using Data = System.Collections.Generic.Dictionary<string, object>;

namespace YehyangStudio
{
    public sealed partial class Editor
    {
        private static readonly string[] ToolNames = { "미디어", "가사", "제목·텍스트", "효과", "전환", "세로 구도" };
        private Window toolWindow;
        private TabControl toolTabs;
        private TextBlock toolStatus;
        private readonly StackPanel[] toolPages = new StackPanel[6];
        private readonly ScrollViewer[] toolScroll = new ScrollViewer[6];
        private int toolRevision = -1, toolCaption = -1;
        private string toolScene = "", toolMusic = "", toolTitle = "", toolEffect = "";
        private string toolMainSelection = "", toolLyricText = "";
        private bool toolReplaceLyrics, toolCommand;
        private double toolRangeStart, toolRangeEnd = -1;
        private DispatcherTimer toolRangeTimer;
        private EffectPlacement effectPlacement;

        private void OpenTools(int tabIndex)
        {
            if (effectPlacement != null) EndEffectPlacement(true);
            tabIndex = Math.Max(0, Math.Min(ToolNames.Length - 1, tabIndex));
            if (toolWindow == null)
            {
                toolWindow = new Window { Title = "편집 도구", ShowInTaskbar = false,
                    Width = 570, Height = 690, MinWidth = 375, MinHeight = 360,
                    WindowStartupLocation = WindowStartupLocation.Manual };
                StudioDialog.Apply(toolWindow, Window);
                Rect bounds = SystemParameters.WorkArea;
                toolWindow.Width = Math.Min(toolWindow.Width, bounds.Width);
                toolWindow.Height = Math.Min(toolWindow.Height, bounds.Height);
                toolWindow.Left = Math.Max(bounds.Left, Math.Min(bounds.Right - toolWindow.Width, Window.Left + 12));
                toolWindow.Top = Math.Max(bounds.Top, Math.Min(bounds.Bottom - toolWindow.Height, Window.Top + 58));
                var layout = new DockPanel { Background = ColorBrush("#202328") };
                toolStatus = new TextBlock { Foreground = ColorBrush("#F0B965"), TextWrapping = TextWrapping.Wrap,
                    FontSize = 12, Margin = new Thickness(15, 6, 15, 8), Visibility = Visibility.Collapsed };
                DockPanel.SetDock(toolStatus, Dock.Bottom); layout.Children.Add(toolStatus);
                toolTabs = new TabControl { Padding = new Thickness(0), Background = ColorBrush("#202328"),
                    BorderBrush = ColorBrush("#393E45"), BorderThickness = new Thickness(0, 1, 0, 0) };

                for (int i = 0; i < ToolNames.Length; i++)
                {
                    toolPages[i] = new StackPanel { Margin = new Thickness(15, 3, 15, 18) };
                    toolScroll[i] = new ScrollViewer { VerticalScrollBarVisibility = ScrollBarVisibility.Auto,
                        HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled, Content = toolPages[i],
                        Background = ColorBrush("#202328") };
                    var tab = new TabItem { Header = ToolNames[i], Content = toolScroll[i] };
                    AutomationProperties.SetName(tab, ToolNames[i]);
                    toolTabs.Items.Add(tab);
                }
                toolTabs.SelectionChanged += (s, e) => {
                    if (ReferenceEquals(e.OriginalSource, toolTabs)) DrawToolPage(false);
                };
                layout.Children.Add(toolTabs); toolWindow.Content = layout;
                toolWindow.Closed += (s, e) => {
                    EndEffectPlacement(false);
                    if (toolRangeTimer != null) toolRangeTimer.Stop();
                    toolWindow = null; toolTabs = null; toolStatus = null;
                    Array.Clear(toolPages, 0, toolPages.Length); Array.Clear(toolScroll, 0, toolScroll.Length);
                };
                toolWindow.PreviewKeyDown += (s,e) => {
                    if (e.Key == Key.Escape && !(Keyboard.FocusedElement is ComboBox)) {
                        e.Handled = true; toolWindow.Close();
                    }
                };
                toolWindow.Show();
            }
            if (toolWindow.WindowState == WindowState.Minimized) toolWindow.WindowState = WindowState.Normal;
            if (tabIndex == 1 && toolCaption < 0)
                toolCaption = captions.FindIndex(c => Values.Num(c,"at",0) <= position && position < Values.Num(c,"end",0));
            toolTabs.SelectedIndex = tabIndex;
            toolMainSelection = selected;
            if (scenes.Any(c => Values.Str(c, "id") == selected)) toolScene = selected;
            DrawToolPage(false);
            toolWindow.Activate();
        }

        partial void RefreshManualTools()
        {
            if (effectPlacement != null && (busy || closed || candidateMode || effectPlacement.Revision != revision))
            {
                EndEffectPlacement(!closed);
                ToolMessage("미리보기 위치 지정을 취소했습니다.");
            }
            if (toolWindow == null || toolTabs == null || toolTabs.SelectedIndex < 0) return;
            var page = toolPages[toolTabs.SelectedIndex];
            if (page != null) page.IsEnabled = ready && !busy && !toolCommand;
            if (toolRevision == revision && selected == toolMainSelection) return;
            if (selected != toolMainSelection && scenes.Any(c => Values.Str(c, "id") == selected)) toolScene = selected;
            toolMainSelection = selected;
            DrawToolPage(true);
        }

        partial void ResetManualTools()
        {
            if (toolRangeTimer != null) toolRangeTimer.Stop();
            EndEffectPlacement(true);
            toolScene = toolMusic = toolTitle = toolEffect = toolMainSelection = toolTransitionLeft = "";
            toolLyricText = ""; toolNewEffect = "overlay"; toolCaption = -1; toolReplaceLyrics = false;
            toolRangeStart = 0; toolRangeEnd = -1; toolRevision = -1;
            ToolMessage("");
        }

        private void DrawToolPage(bool retainScroll)
        {
            if (toolWindow == null || toolTabs == null) return;
            int tab = toolTabs.SelectedIndex;
            if (tab < 0 || tab >= toolPages.Length || toolPages[tab] == null) return;
            toolRevision = revision;
            var page = toolPages[tab];
            double scroll = retainScroll ? toolScroll[tab].VerticalOffset : 0;
            page.Children.Clear();
            switch (tab)
            {
                case 0: ToolMedia(page); break;
                case 1: ToolLyrics(page); break;
                case 2: ToolTitles(page); break;
                case 3: ToolEffects(page); break;
                case 4: ToolTransitions(page); break;
                case 5: ToolFraming(page); break;
            }
            page.IsEnabled = ready && !busy && !toolCommand;
            toolScroll[tab].ScrollToVerticalOffset(scroll);
        }

        private static string ToolText(Data row, string key, string fallback)
        {
            string value = Values.Str(row, key);
            return value.Length > 0 ? value : fallback;
        }

        private static TextBlock ToolLabel(string text)
        {
            return new TextBlock { Text = text, TextWrapping = TextWrapping.Wrap,
                Foreground = ColorBrush("#ACB2BA"), FontSize = 12, Margin = new Thickness(0, 0, 0, 4) };
        }

        private static StackPanel ToolSection(Panel page, string title)
        {
            var box = new StackPanel();
            box.Children.Add(new TextBlock { Text = title, Foreground = ColorBrush("#F2F3F0"),
                FontSize = 16, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 0, 9) });
            page.Children.Add(new Border { BorderBrush = ColorBrush("#393E45"), BorderThickness = new Thickness(0, 0, 0, 1),
                Padding = new Thickness(0, 14, 0, 13), Child = box });
            return box;
        }

        private static UniformGrid ToolRow(Panel parent, int columns)
        {
            var row = new UniformGrid { Columns = columns, Rows = 1 };
            parent.Children.Add(row); return row;
        }

        private static T ToolField<T>(Panel parent, string label, T control) where T : Control
        {
            var field = new StackPanel { Margin = new Thickness(0, 0, 9, 8) };
            field.Children.Add(ToolLabel(label));
            AutomationProperties.SetName(control, label);
            control.MinHeight = 29; field.Children.Add(control); parent.Children.Add(field);
            return control;
        }

        private static TextBox ToolInput(Panel parent, string label, string text, bool multiline = false)
        {
            return ToolField(parent, label, new TextBox { Text = text, Padding = new Thickness(6, 3, 6, 3),
                AcceptsReturn = multiline, TextWrapping = multiline ? TextWrapping.Wrap : TextWrapping.NoWrap,
                Height = multiline ? 64 : double.NaN, VerticalContentAlignment = multiline ? VerticalAlignment.Top : VerticalAlignment.Center,
                VerticalScrollBarVisibility = multiline ? ScrollBarVisibility.Auto : ScrollBarVisibility.Hidden });
        }

        private static string ToolFormat(double n) { return n.ToString("0.###", CultureInfo.InvariantCulture); }

        private static TextBox ToolColor(Panel parent, string label, string value)
        {
            var field = new StackPanel { Margin = new Thickness(0,0,9,8) };
            field.Children.Add(ToolLabel(label));
            var row = new DockPanel();
            var swatch = new Button { Padding = new Thickness(4), Margin = new Thickness(4,0,0,0), MinWidth = 29, MinHeight = 29,
                ToolTip = "색상 선택" };
            AutomationProperties.SetName(swatch, label + " 색상 선택");
            var chip = new Border { Width = 16, Height = 16, BorderBrush = ColorBrush("#85898B"), BorderThickness = new Thickness(1) };
            swatch.Content = chip;
            var input = new TextBox { Text = value, MinHeight = 29, Padding = new Thickness(5,3,3,3) };
            AutomationProperties.SetName(input, label);
            Action paint = () => {
                string hex = input.Text.Trim();
                if (hex.Length == 7 && hex[0]=='#' && hex.Skip(1).All(Uri.IsHexDigit)) chip.Background = ColorBrush(hex);
            };
            paint(); input.TextChanged += (s,e)=>paint();
            string[] colors = {"#FFFFFF","#17191D","#FFE4A5","#F0B965","#76CF9E","#85C9EF","#F0AEB9","#B6A5F3"};
            string[] names = {"흰색","검정","연한 노랑","금색","연두","하늘색","분홍","연보라"};
            var menu = new ContextMenu { PlacementTarget = swatch, Placement = PlacementMode.Bottom };
            for (int i=0; i<colors.Length; i++) {
                string hex = colors[i];
                var option = new MenuItem { Header = names[i], Icon = new Border { Width=15, Height=15, Background=ColorBrush(hex) } };
                option.Click += (s,e)=>input.Text=hex;
                menu.Items.Add(option);
            }
            swatch.Click += (s,e)=>menu.IsOpen=true;
            DockPanel.SetDock(swatch,Dock.Right); row.Children.Add(swatch); row.Children.Add(input);
            field.Children.Add(row); parent.Children.Add(field); return input;
        }
        private static TextBox ToolNumber(Panel parent, string label, double value)
        {
            return ToolInput(parent, label, ToolFormat(value));
        }

        private static double ToolValue(TextBox input)
        {
            double number;
            if ((!double.TryParse(input.Text, NumberStyles.Float, CultureInfo.CurrentCulture, out number)
                && !double.TryParse(input.Text, NumberStyles.Float, CultureInfo.InvariantCulture, out number))
                || double.IsNaN(number) || double.IsInfinity(number))
                throw new ArgumentException(AutomationProperties.GetName(input) + " 값을 숫자로 입력해 주세요.");
            return number;
        }

        private static ComboBox ToolChoice(Panel parent, string label, IEnumerable<string> names, int index)
        {
            var combo = ToolField(parent, label, new ComboBox { ItemsSource = names.ToArray(),
                MaxDropDownHeight = 270, VerticalContentAlignment = VerticalAlignment.Center });
            combo.SelectedIndex = index >= 0 && index < combo.Items.Count ? index : -1;
            return combo;
        }

        private static ComboBox ToolEnum(Panel parent, string label, string[] names, string[] keys, string value)
        {
            int index = Array.IndexOf(keys, value);
            var combo = ToolChoice(parent, label, names, Math.Max(0, index)); combo.Tag = keys;
            return combo;
        }

        private static string ToolKey(ComboBox combo) { return ((string[])combo.Tag)[Math.Max(0, combo.SelectedIndex)]; }

        private static CheckBox ToolCheck(Panel parent, string label, bool value)
        {
            var check = new CheckBox { Content = label, IsChecked = value, Foreground = ColorBrush("#F2F3F0"),
                Margin = new Thickness(0, 3, 12, 8), VerticalContentAlignment = VerticalAlignment.Center };
            parent.Children.Add(check); return check;
        }

        private static WrapPanel ToolActions(Panel parent)
        {
            var row = new WrapPanel(); parent.Children.Add(row); return row;
        }

        private Button ToolButton(Panel parent, string name, Func<Task> run, bool enabled = true)
        {
            var button = new Button { Content = name, IsEnabled = enabled,
                Padding = new Thickness(10, 5, 10, 5), Margin = new Thickness(0, 3, 6, 2), MinHeight = 29 };
            AutomationProperties.SetName(button, name);
            button.Click += async (s, e) => {
                if (toolCommand || busy || !ready) return;
                toolCommand = true; RefreshManualTools();
                try { await run(); }
                catch (Exception ex) { ToolMessage(ex.Message); ReportError(ex); }
                finally { toolCommand = false; RefreshManualTools(); }
            };
            parent.Children.Add(button); return button;
        }

        private void ToolMessage(string message)
        {
            if (toolStatus == null) return;
            toolStatus.Text = message; toolStatus.Visibility = string.IsNullOrWhiteSpace(message) ? Visibility.Collapsed : Visibility.Visible;
        }

        private async Task<Data> ToolRequest(string action, Data args)
        {
            args["revision"] = toolRevision; args["position"] = position;
            var response = await Work(action, args, false);
            ToolMessage(response == null ? El<TextBlock>("Status").Text : Values.Str(response, "message"));
            return response;
        }

        private Task<Data> ToolEdit(params Data[] operations)
        {
            return ToolRequest("edit", Values.Fields("operations", operations));
        }

        private string ToolPick(string name, string filter)
        {
            var dialog = new OpenFileDialog { Title = name, Filter = filter, Multiselect = false, CheckFileExists = true };
            return dialog.ShowDialog(toolWindow) == true ? dialog.FileName : null;
        }

        private static int ToolIndex(List<Data> rows, string id)
        {
            return rows.Count == 0 ? -1 : Math.Max(0, rows.FindIndex(r => Values.Str(r, "id") == id));
        }

        private static string[] ToolLabels(List<Data> rows, string key)
        {
            return rows.Select((r, i) => (i + 1) + ". " + Values.Str(r, key).Replace("\r", " ").Replace("\n", " ")).ToArray();
        }

        private void ToolSelect(ComboBox box, Action<int> change)
        {
            box.SelectionChanged += (s,e) => { if (box.SelectedIndex >= 0) { change(box.SelectedIndex); DrawToolPage(true); } };
        }

        private static Data ToolOp(string operation, params object[] fields)
        {
            var data = Values.Fields(fields); data["op"] = operation; return data;
        }

        private static void ToolChange(Data op, Data row, string key, TextBox input, double fallback, double scale = 1)
        {
            double shown = Values.Num(row, key, fallback) * scale;
            if (input.Text.Trim() != ToolFormat(shown)) op[key] = ToolValue(input) / scale;
        }

        private async Task ToolApplyChanged(Data op, int fixedFields)
        {
            if (op.Count > fixedFields) await ToolEdit(op);
            else ToolMessage("바뀐 값이 없습니다.");
        }

        private async Task ToolRelink(Data row)
        {
            string path = ToolPick("같은 원본 파일을 선택하세요", "모든 미디어 파일|*.*");
            if (path != null) await ToolRequest("relink", Values.Fields("oldPath", Values.Str(row,"path"), "path", path));
        }

        private void ToolMedia(Panel page)
        {
            var add = ToolActions(ToolSection(page, "자료 가져오기"));
            ToolButton(add, "이미지·영상 추가", () => PickImport(false, position));
            ToolButton(add, "찬양·음악 추가", () => PickImport(true, position));

            var box = ToolSection(page, "장면");
            int ix = ToolIndex(scenes, toolScene);
            if (ix < 0) box.Children.Add(ToolLabel("추가한 사진과 영상을 여기에서 고칠 수 있습니다."));
            else
            {
                var clip = scenes[ix]; string id = Values.Str(clip, "id"); toolScene = id;
                var list = ToolChoice(box, "장면 선택", ToolLabels(scenes, "name"), ix);
                ToolSelect(list, n => { toolScene = selected = Values.Str(scenes[n], "id");
                    toolMainSelection = selected; Seek(Values.Num(scenes[n],"at",0), false); DrawTracks(); });
                bool photo = Values.Str(clip, "kind") == "image";
                var time = ToolRow(box, photo ? 1 : 3);
                var start = photo ? null : ToolNumber(time, "원본 시작 (초)", Values.Num(clip, "start", 0));
                var length = ToolNumber(time, "장면 길이 (초)", Values.Num(clip, "duration", 1));
                var volume = photo ? null : ToolNumber(time, "영상 음량 (%)", 100 * Values.Num(clip, "volume", 1));
                var actions = ToolActions(box);
                ToolButton(actions, "장면 설정 적용", async () => {
                    var op = ToolOp("set_clip", "clip", id); ToolChange(op, clip, "duration", length, 1);
                    if (!photo) { ToolChange(op, clip, "start", start, 0); ToolChange(op, clip, "volume", volume, 1, 100); }
                    await ToolApplyChanged(op, 2);
                });
                ToolButton(actions, "앞으로", () => ToolEdit(ToolOp("move_clip","clip",id,"to",ix)), ix > 0);
                ToolButton(actions, "뒤로", () => ToolEdit(ToolOp("move_clip","clip",id,"to",ix + 2)), ix + 1 < scenes.Count);
                ToolButton(actions, "장면 삭제", () => ToolEdit(ToolOp("remove_clip","clip",id)));
                ToolButton(actions, "장면 원본 다시 연결", () => ToolRelink(clip));
            }

            var sound = ToolSection(page, "찬양과 배경 음악");
            int mi = ToolIndex(music, toolMusic);
            if (mi < 0) sound.Children.Add(ToolLabel("찬양이나 음악 파일을 추가하면 음량과 시간을 조절할 수 있습니다."));
            else
            {
                var song = music[mi]; string id = Values.Str(song, "id"); toolMusic = id;
                var list = ToolChoice(sound, "음악 선택", ToolLabels(music,"name"), mi);
                ToolSelect(list, n => toolMusic = Values.Str(music[n],"id"));
                var t = ToolRow(sound, 3);
                var at = ToolNumber(t, "배치 위치 (초)", Values.Num(song,"at",0));
                var start = ToolNumber(t, "음원 시작 (초)", Values.Num(song,"start",0));
                var len = ToolNumber(t, "재생 길이 (초)", Values.Num(song,"duration",1));
                var levels = ToolRow(sound, 3);
                var vol = ToolNumber(levels, "음악 음량 (%)", 100 * Values.Num(song,"volume",1));
                var fadeIn = ToolNumber(levels, "페이드인 (초)", Values.Num(song,"fade_in",0));
                var fadeOut = ToolNumber(levels, "페이드아웃 (초)", Values.Num(song,"fade_out",0));
                var actions = ToolActions(sound);
                ToolButton(actions, "음악 설정 적용", async () => {
                    var op = ToolOp("set_music","music",id);
                    ToolChange(op,song,"at",at,0); ToolChange(op,song,"start",start,0); ToolChange(op,song,"duration",len,1);
                    ToolChange(op,song,"volume",vol,1,100); ToolChange(op,song,"fade_in",fadeIn,0); ToolChange(op,song,"fade_out",fadeOut,0);
                    await ToolApplyChanged(op,2);
                });
                ToolButton(actions, "음악 길이에 사진 맞추기", () => ToolEdit(ToolOp("fit_images","music",id)),
                    scenes.Any(row => Values.Str(row,"kind") == "image"));
                ToolButton(actions, "음악 삭제", () => ToolEdit(ToolOp("remove_music","music",id)));
                ToolButton(actions, "음원 다시 연결", () => ToolRelink(song));
            }

            var logo = ToolSection(page, "시작 로고");
            var lengthBox = ToolNumber(logo, "로고 표시 시간 (초)", duration > 0 ? Math.Min(2,duration) : 2);
            ToolButton(ToolActions(logo), "시작 로고 이미지 선택", async () => {
                double end = ToolValue(lengthBox);
                if (end <= 0) throw new ArgumentException("로고 표시 시간은 0초보다 길어야 합니다.");
                string path = ToolPick("시작 로고 선택", "이미지|*.png;*.jpg;*.jpeg;*.bmp;*.webp;*.tif;*.tiff|모든 파일|*.*");
                if (path == null) return;
                var before = Values.Rows(project,"effects").Select(e => Values.Str(e,"id")).ToArray();
                var result = await ToolEdit(ToolOp("set_effect","kind","overlay","path",path,"at",0,"end",end,
                    "scale",0.35,"x",0.5,"y",0.5,"opacity",1));
                if (result != null) ToolOpenCreatedEffect(before);
            });
        }

        private void ToolLyrics(Panel page)
        {
            var files = ToolSection(page, "가사 가져오기");
            int mi = ToolIndex(music, toolMusic);
            if (mi >= 0)
            {
                var choice = ToolChoice(files, "인식할 찬양", ToolLabels(music,"name"), mi);
                toolMusic = Values.Str(music[mi],"id");
                ToolSelect(choice, n => toolMusic = Values.Str(music[n],"id"));
            }
            var videos = scenes.Where(c => Values.Str(c,"kind")=="video").ToList();
            string voiceClip = "";
            if (mi < 0 && videos.Count > 0)
            {
                int vi = ToolIndex(videos,toolScene);
                voiceClip = Values.Str(videos[vi],"id");
                var choice = ToolChoice(files,"인식할 영상 소리",ToolLabels(videos,"name"),vi);
                ToolSelect(choice,n => toolScene=Values.Str(videos[n],"id"));
            }
            var replace = ToolCheck(files, "기존 자막을 새 가사로 교체", toolReplaceLyrics);
            replace.Checked += (s,e) => toolReplaceLyrics = true; replace.Unchecked += (s,e) => toolReplaceLyrics = false;
            var actions = ToolActions(files);
            ToolButton(actions, "자동 가사 만들기", async () => {
                var fields = Values.Fields("replace", toolReplaceLyrics);
                if (mi >= 0) fields["music"] = toolMusic;
                else if (voiceClip.Length > 0) fields["clip"]=voiceClip;
                await ToolRequest("auto_lyrics", fields);
            }, mi >= 0 || scenes.Any(c => Values.Str(c,"kind") == "video"));
            ToolButton(actions, "SRT 가져오기", async () => {
                string path = ToolPick("시간이 있는 가사 파일 선택","SRT 자막|*.srt|모든 파일|*.*");
                if (path != null) await ToolRequest("import_srt", Values.Fields("path",path,"replace",toolReplaceLyrics));
            });
            var plain = ToolInput(files, "가사 원문 (부르는 순서대로 한 줄씩)", toolLyricText, true);
            plain.TextChanged += (s,e) => toolLyricText = plain.Text;
            ToolButton(ToolActions(files), "원문을 음악에 맞추기", async () => {
                if (string.IsNullOrWhiteSpace(plain.Text)) throw new ArgumentException("싱크를 맞출 가사 원문을 입력해 주세요.");
                var fields = Values.Fields("text",plain.Text,"replace",toolReplaceLyrics);
                if (mi >= 0) fields["music"] = toolMusic;
                else if (voiceClip.Length > 0) fields["clip"]=voiceClip;
                await ToolRequest("align_lyrics",fields);
            }, mi >= 0 || scenes.Any(c => Values.Str(c,"kind") == "video"));

            var box = ToolSection(page, "자막 편집");
            if (toolCaption >= captions.Count) toolCaption = -1;
            var selectedCaption = ToolChoice(box, "편집할 자막", new[] {"새 자막"}.Concat(ToolLabels(captions,"text")), toolCaption + 1);
            ToolSelect(selectedCaption, n => toolCaption = n - 1);
            if (captions.Count > 0) ToolButton(ToolActions(box), "현재 위치의 자막 선택", () => {
                int match = captions.FindIndex(c => Values.Num(c,"at",0) <= position && position < Values.Num(c,"end",0));
                if (match < 0) ToolMessage("현재 위치에 자막이 없습니다.");
                else { toolCaption=match; DrawToolPage(true); }
                return Task.FromResult(true);
            });
            Data old = toolCaption < 0 ? null : captions[toolCaption];
            var timing = ToolRow(box, 2);
            var left = ToolNumber(timing, "자막 시작 (초)", Values.Num(old,"at",position));
            var right = ToolNumber(timing, "자막 끝 (초)", Values.Num(old,"end",ToolNewEnd()));
            var text = ToolInput(box, "자막 문구", Values.Str(old,"text"), true);
            var edit = ToolActions(box);
            int number = toolCaption + 1;
            ToolButton(edit, old == null ? "자막 추가" : "자막 수정 적용", async () => {
                if (string.IsNullOrWhiteSpace(text.Text)) throw new ArgumentException("자막 문구를 입력해 주세요.");
                if (old != null) {
                    var op = ToolOp("edit_caption","caption",number);
                    ToolChange(op,old,"at",left,position); ToolChange(op,old,"end",right,ToolNewEnd());
                    if (text.Text != Values.Str(old,"text")) op["text"] = text.Text;
                    await ToolApplyChanged(op,2);
                } else {
                    double at = ToolValue(left);
                    if (await ToolEdit(ToolOp("add_caption","at",at,"end",ToolValue(right),"text",text.Text)) != null) {
                        toolCaption = captions.FindLastIndex(c => Values.Str(c,"text") == text.Text && Math.Abs(Values.Num(c,"at",0)-at)<0.001);
                        DrawToolPage(true);
                    }
                }
            });
            ToolButton(edit, "현재 위치를 시작으로", () => { left.Text = ToolFormat(position); return Task.FromResult(true); });
            if (old != null) ToolButton(edit,"선택 자막 삭제", async () => {
                if (await ToolEdit(ToolOp("remove_caption","caption",number)) != null) { toolCaption=-1; DrawToolPage(true); }
            });
            ToolCaptionStyle(page);
        }

        private double ToolNewEnd()
        {
            return duration > position + 0.05 ? Math.Min(duration, position + 3) : position + 3;
        }

        private void ToolCaptionStyle(Panel page)
        {
            var box = ToolSection(page, "자막 글꼴과 전환");
            var style = Values.Get(project,"caption_style") as Data;
            var row = ToolRow(box, 3);
            var size = ToolNumber(row,"글씨 크기 (px)",Values.Num(style,"size",57));
            var outline = ToolNumber(row,"테두리 두께 (px)",Values.Num(style,"outline",0));
            var color = ToolColor(row,"글자색",ToolText(style,"color","#FFFFFF"));
            var row2 = ToolRow(box,3);
            var align = ToolEnum(row2,"정렬",new[]{"왼쪽","가운데","오른쪽"},new[]{"left","center","right"},ToolText(style,"align","center"));
            var trans = ToolEnum(row2,"자막 전환",new[]{"즉시","페이드","디졸브"},new[]{"cut","fade","dissolve"},ToolText(style,"transition","cut"));
            var len = ToolNumber(row2,"전환 길이 (초)",Values.Num(style,"transition_duration",0.3));
            var shadow = ToolCheck(box,"글자 그림자",Equals(Values.Get(style,"shadow"),true));
            ToolButton(ToolActions(box),"자막 스타일 적용", () => ToolEdit(ToolOp("set_caption_style","size",ToolValue(size),"outline",ToolValue(outline),
                "color",color.Text.Trim(),"align",ToolKey(align),"transition",ToolKey(trans),
                "transition_duration",ToolValue(len),"shadow",shadow.IsChecked == true)));
        }

        private void ToolTitles(Panel page)
        {
            var box = ToolSection(page,"제목과 화면 텍스트");
            var rows = Values.Rows(project,"titles");
            int ix = rows.FindIndex(r => Values.Str(r,"id") == toolTitle);
            var labels = rows.Select(r => "트랙 " + Values.Str(r,"track") + "  " + Values.Str(r,"text").Replace("\n"," "));
            var choice = ToolChoice(box,"편집할 텍스트",new[] {"새 텍스트"}.Concat(labels), ix+1);
            ToolSelect(choice, n => toolTitle = n == 0 ? "" : Values.Str(rows[n-1],"id"));
            Data old = ix < 0 ? null : rows[ix];
            var text = ToolInput(box,"제목 또는 텍스트",Values.Str(old,"text"),true);
            var clock = ToolRow(box,3);
            var track = ToolChoice(clock,"텍스트 트랙",new[]{"텍스트 1","텍스트 2"},(int)Values.Num(old,"track",1)-1);
            var at = ToolNumber(clock,"시작 (초)",Values.Num(old,"at",position));
            var end = ToolNumber(clock,"끝 (초)",Values.Num(old,"end",ToolNewEnd()));
            var type = ToolRow(box,3);
            var fonts = new[] {"맑은 고딕","맑은 고딕 굵게","바탕"};
            var font = ToolEnum(type,"글꼴",fonts,fonts,ToolText(old,"font",fonts[1]));
            var size = ToolNumber(type,"글씨 크기 (px)",Values.Num(old,"size",82));
            var color = ToolColor(type,"글자색",ToolText(old,"color","#FFFFFF"));
            var placement = ToolRow(box,3);
            var align = ToolEnum(placement,"정렬",new[]{"왼쪽","가운데","오른쪽"},new[]{"left","center","right"},ToolText(old,"align","center"));
            var vertical = ToolEnum(placement,"화면 위치",new[]{"위","가운데","아래"},new[]{"top","center","bottom"},ToolText(old,"position","center"));
            var look = ToolEnum(placement,"글자 배경",new[]{"일반","테두리","배경 상자"},new[]{"plain","outline","box"},ToolText(old,"appearance","outline"));
            var motion = ToolRow(box,2);
            var animation = ToolEnum(motion,"등장 효과",new[]{"즉시","밀기","타자"},new[]{"none","slide","typewriter"},ToolText(old,"animation","none"));
            var animationTime = ToolNumber(motion,"등장 시간 (초)",Values.Num(old,"animation_duration",0.5));
            var actions = ToolActions(box);
            ToolButton(actions, old == null ? "텍스트 추가" : "텍스트 수정 적용", async () => {
                if (string.IsNullOrWhiteSpace(text.Text)) throw new ArgumentException("넣을 텍스트를 입력해 주세요.");
                var op = ToolOp("set_title","track",track.SelectedIndex+1,"text",text.Text,"at",ToolValue(at),"end",ToolValue(end),
                    "size",ToolValue(size),"font",ToolKey(font),"color",color.Text.Trim(),"align",ToolKey(align),"position",ToolKey(vertical),
                    "appearance",ToolKey(look),"animation",ToolKey(animation),"animation_duration",ToolValue(animationTime));
                if (old != null) op["id"] = Values.Str(old,"id");
                if (await ToolEdit(op) != null && old == null) {
                    var added = Values.Rows(project,"titles").FirstOrDefault(t => !rows.Any(r => Values.Str(r,"id")==Values.Str(t,"id")));
                    toolTitle = Values.Str(added,"id"); DrawToolPage(true);
                }
            });
            if (old != null) ToolButton(actions, "선택 텍스트 삭제", async () => {
                if (await ToolEdit(ToolOp("remove_title","id",Values.Str(old,"id"))) != null) { toolTitle=""; DrawToolPage(true); }
            });
        }

        private string toolNewEffect = "overlay";
        private static readonly string[] EffectKeys = {"overlay","spectrum","light"};
        private static readonly string[] EffectLabels = {"이미지·영상 오버레이","소리 스펙트럼","빛 효과"};

        private static string ToolEffectName(Data effect)
        {
            int n = Array.IndexOf(EffectKeys, Values.Str(effect,"kind"));
            string label = n < 0 ? "효과" : EffectLabels[n];
            if (n == 0) label = System.IO.Path.GetFileName(Values.Str(effect,"path"));
            return Values.Time(Values.Num(effect,"at",0)) + "   " + label;
        }

        private void ToolOpenCreatedEffect(string[] before)
        {
            var added = Values.Rows(project,"effects").FirstOrDefault(x => !before.Contains(Values.Str(x,"id")));
            if (added != null) toolEffect = Values.Str(added,"id");
            if (toolWindow != null) { toolTabs.SelectedIndex = 3; DrawToolPage(true); }
        }

        private void ToolEffects(Panel page)
        {
            var box = ToolSection(page,"화면 효과와 오버레이");
            var rows = Values.Rows(project,"effects");
            int ix = rows.FindIndex(r => Values.Str(r,"id") == toolEffect);
            var choice = ToolChoice(box,"편집할 효과",new[] {"새 효과"}.Concat(rows.Select(ToolEffectName)),ix+1);
            ToolSelect(choice, n => toolEffect = n == 0 ? "" : Values.Str(rows[n-1],"id"));
            Data old = ix < 0 ? null : rows[ix];
            string kind = ToolText(old,"kind",toolNewEffect);
            if (old == null)
            {
                var kinds = ToolEnum(box,"효과 종류",EffectLabels,EffectKeys,kind);
                ToolSelect(kinds,n => toolNewEffect=EffectKeys[n]);
            }
            var clock = ToolRow(box,2);
            var at = ToolNumber(clock,"효과 시작 (초)",Values.Num(old,"at",position));
            var end = ToolNumber(clock,"효과 끝 (초)",Values.Num(old,"end",ToolNewEnd()));
            TextBox path = null;
            CheckBox key = null;
            ComboBox effectStyle = null;
            TextBox color = null;
            if (kind == "overlay")
            {
                path = ToolInput(box,"오버레이 파일",Values.Str(old,"path"));
                var source = ToolActions(box);
                ToolButton(source,"이미지·영상 선택", () => {
                    string file = ToolPick("오버레이 원본 선택","이미지·영상|" + VideoFiles + ";*.png;*.jpg;*.jpeg;*.webp;*.bmp;*.tif;*.tiff|모든 파일|*.*");
                    if (file != null) path.Text=file;
                    return Task.FromResult(true);
                });
                key = ToolCheck(box,"검은 배경 제거",Equals(Values.Get(old,"remove_black"),true));
            }
            else
            {
                var options = ToolRow(box,2);
                effectStyle = kind=="light"
                    ? ToolEnum(options,"빛 모양",new[]{"부드러운 빛","반짝이는 입자"},new[]{"glow","particles"},ToolText(old,"style","glow"))
                    : ToolEnum(options,"스펙트럼 모양",new[]{"막대","선"},new[]{"bars","line"},ToolText(old,"style","bars"));
                color=ToolColor(options,"효과 색",ToolText(old,"color","#FFE4A5"));
            }
            var sizeRow = ToolRow(box,2);
            var scale=ToolNumber(sizeRow,"화면 너비 대비 크기 (%)",100*Values.Num(old,"scale",kind=="overlay"?0.4:0.7));
            var opacity=ToolNumber(sizeRow,"불투명도 (%)",100*Values.Num(old,"opacity",1));
            var place=ToolRow(box,2);
            var x = ToolNumber(place,"가로 위치 (왼쪽 0~오른쪽 100)",100*Values.Num(old,"x",0.5));
            var y = ToolNumber(place,"세로 위치 (위 0~아래 100)",100*Values.Num(old,"y",kind=="spectrum"?0.82:0.5));
            var enabled = ToolCheck(box,"이 효과 표시",!Equals(Values.Get(old,"enabled"),false));
            var actions=ToolActions(box);
            ToolButton(actions, old==null?"효과 추가":"효과 수정 적용",async () => {
                var op=ToolOp("set_effect","kind",kind,"at",ToolValue(at),"end",ToolValue(end),"enabled",enabled.IsChecked==true,
                    "scale",ToolValue(scale)/100,"opacity",ToolValue(opacity)/100,"x",ToolValue(x)/100,"y",ToolValue(y)/100);
                if (old!=null) op["id"]=Values.Str(old,"id");
                if (kind=="overlay") {
                    if (string.IsNullOrWhiteSpace(path.Text) || !File.Exists(path.Text.Trim()))
                        throw new ArgumentException("오버레이로 쓸 이미지나 영상 파일을 선택해 주세요.");
                    op["path"]=System.IO.Path.GetFullPath(path.Text.Trim()); op["remove_black"]=key.IsChecked==true;
                } else {
                    op["style"]=ToolKey(effectStyle); op["color"]=color.Text.Trim();
                }
                if (await ToolEdit(op)!=null && old==null) ToolOpenCreatedEffect(rows.Select(r=>Values.Str(r,"id")).ToArray());
            });
            if(old!=null) ToolButton(actions,"선택 효과 삭제",async () => {
                if(await ToolEdit(ToolOp("remove_effect","id",Values.Str(old,"id")))!=null) { toolEffect=""; DrawToolPage(true); }
            });
            if (old != null) ToolButton(actions, "미리보기에서 위치 지정", () => BeginEffectPlacement(old), duration > 0 && !candidateMode);
        }

        private sealed class EffectPlacement
        {
            internal Data Effect;
            internal int Revision;
            internal Grid Viewer, Layer;
            internal Canvas Surface;
            internal Border Outline;
            internal Rect Frame, Bounds;
            internal double SourceAspect, X, Y;
            internal bool Dragging, Moved, Grabbed;
            internal Point Pressed, Grip;
        }

        private static double OverlayAspect(string path)
        {
            // Use the same local decoder family as export, including rotated and anamorphic sources.
            string root = Environment.GetEnvironmentVariable("CHURCH_ROOT") ?? AppDomain.CurrentDomain.BaseDirectory;
            string executable = new[] { System.IO.Path.Combine(root, "vendor", "ffmpeg", "ffprobe.exe"),
                System.IO.Path.Combine(root, "vendor", "ffmpeg", "bin", "ffprobe.exe") }.FirstOrDefault(File.Exists) ?? "ffprobe.exe";
            var settings = new ProcessStartInfo {
                FileName = executable, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardOutput = true, RedirectStandardError = true,
                Arguments = "-v error -protocol_whitelist file,pipe -select_streams V:0 -show_entries " +
                    "stream=width,height,sample_aspect_ratio:stream_side_data=rotation -of json \"" + path + "\""
            };
            using (var process = Process.Start(settings))
            {
                var stdout = process.StandardOutput.ReadToEndAsync(); var stderr = process.StandardError.ReadToEndAsync();
                process.WaitForExit();
                string text = stdout.GetAwaiter().GetResult(), detail = stderr.GetAwaiter().GetResult();
                if (process.ExitCode != 0) throw new InvalidDataException("오버레이 크기를 읽지 못했습니다. " + detail);
                var metadata = new JavaScriptSerializer().DeserializeObject(text) as Data;
                var stream = Values.Rows(metadata,"streams").FirstOrDefault();
                double width = Values.Num(stream,"width",0), height = Values.Num(stream,"height",0);
                if (width <= 0 || height <= 0) throw new InvalidDataException("오버레이의 영상 크기를 확인할 수 없습니다.");
                double aspect = width / height;
                string[] sar = Values.Str(stream,"sample_aspect_ratio").Split(':');
                double a,b;
                if (sar.Length == 2 && double.TryParse(sar[0],out a) && double.TryParse(sar[1],out b) && a>0 && b>0) aspect *= a/b;
                var rotation = Values.Rows(stream,"side_data_list").FirstOrDefault(s=>s.ContainsKey("rotation"));
                if (Math.Abs(Values.Num(rotation,"rotation",0)) % 180 == 90) aspect = 1/aspect;
                return aspect;
            }
        }

        private async Task BeginEffectPlacement(Data effect)
        {
            if (!ready || busy || candidateMode || duration <= 0) {
                ToolMessage("편집할 영상을 열고 기본 미리보기로 돌아와 주세요."); return;
            }
            string kind = Values.Str(effect,"kind");
            int before = revision;
            Window inspector = toolWindow;
            double aspect = 0;
            if (kind == "overlay") aspect = await Task.Run(() => OverlayAspect(Values.Str(effect,"path")));
            if (closed || toolWindow == null || !ReferenceEquals(inspector,toolWindow)
                || before != revision || busy || candidateMode || toolEffect != Values.Str(effect,"id")) return;
            PauseHere();
            double start = Values.Num(effect,"at",0), stop = Values.Num(effect,"end",duration);
            if (position < start || position >= stop) UserSeek(start + Math.Min((stop-start)/2, 0.12),false);
            var viewer = El<Grid>("Viewer");
            var surface = new Canvas { Background = Brushes.Transparent, ClipToBounds = true, Focusable = true, Cursor = Cursors.Cross };
            AutomationProperties.SetName(surface,"효과 위치 지정 화면");
            var outline = new Border { BorderBrush = ColorBrush("#F0B965"), BorderThickness = new Thickness(2),
                Background = ColorBrush("#29F0B965"), IsHitTestVisible = false };
            surface.Children.Add(outline);
            var layer = new Grid { ClipToBounds = true };
            layer.Children.Add(surface);
            var hint = new TextBlock { Text = "효과를 놓을 곳을 누르거나 끌어 놓으세요.  Esc로 취소",
                FontSize = 13, Foreground = ColorBrush("#F2F3F0"), TextWrapping=TextWrapping.Wrap };
            if (Equals(Values.Get(effect,"enabled"),false)) hint.Text = "표시가 꺼진 효과입니다. 테두리를 끌어 위치를 정하세요.  Esc로 취소";
            layer.Children.Add(new Border { CornerRadius=new CornerRadius(3), Background=ColorBrush("#E017191D"),
                Padding=new Thickness(8,4,8,4), Margin=new Thickness(8,8,78,0), Child=hint, IsHitTestVisible=false,
                HorizontalAlignment=HorizontalAlignment.Left, VerticalAlignment=VerticalAlignment.Top });
            var cancel = new Button { Content="취소", Margin=new Thickness(8), Padding=new Thickness(8,3,8,3),
                VerticalAlignment=VerticalAlignment.Top, HorizontalAlignment=HorizontalAlignment.Right };
            cancel.Click += (s,e)=>EndEffectPlacement(true);
            layer.Children.Add(cancel);
            effectPlacement = new EffectPlacement { Effect = effect, Revision = before, Viewer = viewer, Layer = layer,
                Surface = surface, Outline = outline, SourceAspect = aspect, X = Values.Num(effect,"x",0.5), Y = Values.Num(effect,"y",0.5) };
            Panel.SetZIndex(layer,100); viewer.Children.Add(layer);
            viewer.SizeChanged += OnPlacementSize;
            Window.PreviewKeyDown += OnPlacementKey; Window.Closed += OnPlacementClosed;
            surface.MouseLeftButtonDown += OnPlacementDown; surface.MouseMove += OnPlacementMove;
            surface.MouseLeftButtonUp += OnPlacementUp; surface.LostMouseCapture += OnPlacementLost;
            ToolMessage("미리보기에서 효과 위치를 지정하고 있습니다.");
            Status("효과 위치를 지정하세요. 마우스를 놓으면 적용됩니다.");
            toolWindow.Hide(); Window.Activate();
            LayoutEffectPlacement(); surface.Focus();
        }

        private void LayoutEffectPlacement()
        {
            var p = effectPlacement;
            if (p == null) return;
            double viewWidth = p.Viewer.ActualWidth, viewHeight = p.Viewer.ActualHeight;
            if (viewWidth <= 0 || viewHeight <= 0) return;
            string[] parts = ToolText(Values.Get(project,"canvas") as Data,"ratio","16:9").Split(':');
            double ratio = Convert.ToDouble(parts[0],CultureInfo.InvariantCulture) / Convert.ToDouble(parts[1],CultureInfo.InvariantCulture);
            double frameWidth = Math.Min(viewWidth,viewHeight * ratio), frameHeight = frameWidth / ratio;
            p.Frame = new Rect((viewWidth-frameWidth)/2,(viewHeight-frameHeight)/2,frameWidth,frameHeight);
            double scale = Values.Num(p.Effect,"scale",0.36);
            double width = frameWidth*scale, height = frameHeight*scale;
            if (p.SourceAspect > 0) { width=Math.Min(width,height*p.SourceAspect); height=width/p.SourceAspect; }
            else if (Values.Str(p.Effect,"kind")=="spectrum") {
                double previewHeight = player.NaturalVideoHeight > 0 ? player.NaturalVideoHeight : (ratio < 1 ? 640 : 360);
                height = Math.Max(12*frameHeight/previewHeight, height*0.34);
            }
            p.Bounds = new Rect(p.Frame.X + (frameWidth-width)*p.X,p.Frame.Y+(frameHeight-height)*p.Y,width,height);
            p.Outline.Width=width; p.Outline.Height=height;
            Canvas.SetLeft(p.Outline,p.Bounds.X); Canvas.SetTop(p.Outline,p.Bounds.Y);
        }

        private void OnPlacementSize(object sender, SizeChangedEventArgs e) { LayoutEffectPlacement(); }
        private void OnPlacementClosed(object sender, EventArgs e) { EndEffectPlacement(false); }
        private void OnPlacementKey(object sender, KeyEventArgs e)
        {
            if (e.Key == Key.Escape) { e.Handled=true; EndEffectPlacement(true); ToolMessage("위치 지정을 취소했습니다."); }
        }

        private void OnPlacementLost(object sender, MouseEventArgs e)
        {
            if (effectPlacement != null && effectPlacement.Dragging) EndEffectPlacement(true);
        }

        private bool PressEffectPoint(Point point)
        {
            var p=effectPlacement;
            if(p==null || p.Frame.Width<=0 || p.Frame.Height<=0 || !p.Frame.Contains(point) || p.Bounds.IsEmpty) return false;
            p.Pressed=point; p.Moved=false; p.Grabbed=p.Bounds.Contains(point); p.Dragging=true;
            p.Grip=new Point(point.X-p.Bounds.Left,point.Y-p.Bounds.Top);
            return true;
        }

        private void OnPlacementDown(object sender, MouseButtonEventArgs e)
        {
            if(effectPlacement==null) return;
            var p=effectPlacement;
            if(!PressEffectPoint(e.GetPosition(p.Surface))) return;
            if(!p.Surface.CaptureMouse()) { p.Dragging=false; return; }
            e.Handled=true;
        }

        private static double ToolFraction(double pos, double available, double fallback)
        {
            return available<=0.001 ? fallback : Math.Max(0, Math.Min(1,pos/available));
        }

        private void MoveEffectPoint(Point point)
        {
            var p=effectPlacement;
            if(p==null || !p.Dragging) return;
            if((point-p.Pressed).Length > 3) p.Moved=true;
            double offsetX = p.Moved && p.Grabbed ? p.Grip.X : p.Bounds.Width/2;
            double offsetY = p.Moved && p.Grabbed ? p.Grip.Y : p.Bounds.Height/2;
            p.X=ToolFraction(point.X-p.Frame.Left-offsetX,p.Frame.Width-p.Bounds.Width,p.X);
            p.Y=ToolFraction(point.Y-p.Frame.Top-offsetY,p.Frame.Height-p.Bounds.Height,p.Y);
            LayoutEffectPlacement();
        }

        private void OnPlacementMove(object sender, MouseEventArgs e)
        {
            var p=effectPlacement;
            if(p!=null && p.Dragging) { MoveEffectPoint(e.GetPosition(p.Surface)); e.Handled=true; }
        }

        private async Task ReleaseEffectPoint(Point point)
        {
            var p=effectPlacement;
            if(p==null || !p.Dragging) return;
            MoveEffectPoint(point); p.Dragging=false;
            string id=Values.Str(p.Effect,"id"),kind=Values.Str(p.Effect,"kind");
            double x=p.X,y=p.Y;
            bool valid = !busy && !closed && !candidateMode && p.Revision == revision;
            EndEffectPlacement(true, "효과 위치를 반영합니다.");
            if (!valid) { ToolMessage("편집 내용이 바뀌어 위치 지정을 취소했습니다."); return; }
            if (Math.Abs(x-Values.Num(p.Effect,"x",0.5)) < 0.00001 && Math.Abs(y-Values.Num(p.Effect,"y",0.5)) < 0.00001) {
                ToolMessage("효과 위치를 유지했습니다."); return;
            }
            await ToolEdit(ToolOp("set_effect","id",id,"kind",kind,"x",x,"y",y));
        }

        private async void OnPlacementUp(object sender, MouseButtonEventArgs e)
        {
            var p=effectPlacement;
            if(p==null || !p.Dragging) return;
            e.Handled=true;
            try { await ReleaseEffectPoint(e.GetPosition(p.Surface)); }
            catch(Exception ex) { EndEffectPlacement(true); ToolMessage(ex.Message); ReportError(ex); }
        }

        private void EndEffectPlacement(bool restore, string message = "미리보기 위치 지정을 취소했습니다.")
        {
            var p=effectPlacement; effectPlacement=null;
            if(p==null) return;
            p.Dragging=false;
            p.Surface.LostMouseCapture-=OnPlacementLost; p.Surface.MouseLeftButtonDown-=OnPlacementDown;
            p.Surface.MouseLeftButtonUp-=OnPlacementUp; p.Surface.MouseMove-=OnPlacementMove;
            if(p.Surface.IsMouseCaptured) p.Surface.ReleaseMouseCapture();
            p.Viewer.SizeChanged-=OnPlacementSize; p.Viewer.Children.Remove(p.Layer);
            Window.PreviewKeyDown-=OnPlacementKey; Window.Closed-=OnPlacementClosed;
            if(restore && !closed && Window.IsVisible && toolWindow!=null) {
                ToolMessage(message);
                if (!busy) Status(message);
                toolWindow.Show(); toolWindow.Activate(); DrawToolPage(true);
            }
        }

        private string toolTransitionLeft = "";
        private void ToolTransitions(Panel page)
        {
            var box = ToolSection(page,"장면 사이 전환");
            if (scenes.Count < 2) box.Children.Add(ToolLabel("장면을 두 개 이상 추가하면 그 사이에 전환을 넣을 수 있습니다."));
            else
            {
                var edges = scenes.Take(scenes.Count-1).ToList();
                int ix = ToolIndex(edges,toolTransitionLeft.Length==0?toolScene:toolTransitionLeft);
                string id=Values.Str(edges[ix],"id"); toolTransitionLeft=id;
                var combo=ToolChoice(box,"전환 위치",edges.Select((r,i) => (i+1)+"번 "+Values.Str(r,"name")+" → "+(i+2)+"번 "+Values.Str(scenes[i+1],"name")),ix);
                ToolSelect(combo,n=>toolTransitionLeft=Values.Str(edges[n],"id"));
                var currentTransition=Values.Rows(project,"transitions").FirstOrDefault(r=>Values.Str(r,"left")==id);
                var fields=ToolRow(box,2);
                var style=ToolEnum(fields,"전환 방식",new[]{"바로 전환","디졸브","왼쪽으로 닦기","오른쪽으로 닦기","위로 닦기","아래로 닦기","도트 격자","모자이크","교차 줌"},
                    new[]{"cut","fade","left","right","up","down","dot","mosaic","zoom"},currentTransition==null?"cut":ToolText(currentTransition,"style","fade"));
                var length=ToolNumber(fields,"전환 길이 (초)",Values.Num(currentTransition,"duration",0.5));
                length.IsEnabled=ToolKey(style)!="cut";
                style.SelectionChanged += (s,e)=>length.IsEnabled=ToolKey(style)!="cut";
                Func<string,Data> transition = left => {
                    string key=ToolKey(style); double seconds=key=="cut"?0:ToolValue(length);
                    if(key!="cut" && seconds<=0) throw new ArgumentException("전환 길이는 0초보다 길어야 합니다.");
                    return ToolOp("transition","left",left,"duration",seconds,"style",key=="cut"?"fade":key);
                };
                var actions=ToolActions(box);
                ToolButton(actions,"이 장면 사이에 적용",()=>ToolEdit(transition(id)));
                ToolButton(actions,"모든 장면 사이에 적용",()=>ToolEdit(edges.Select(row=>transition(Values.Str(row,"id"))).ToArray()));
            }
            var fades=ToolSection(page,"영상의 처음과 끝");
            var face=ToolRow(fades,2);
            var head=ToolNumber(face,"검은 화면에서 나타나기 (초)",Values.Num(project,"fade_in",0));
            var tail=ToolNumber(face,"검은 화면으로 사라지기 (초)",Values.Num(project,"fade_out",0));
            ToolButton(ToolActions(fades),"화면 페이드 적용",()=>ToolEdit(ToolOp("video_fade","fade_in",ToolValue(head),"fade_out",ToolValue(tail))),duration>0);
        }

        private static void ToolRange(TextBox from, TextBox to, double duration, out double start, out double end)
        {
            start=ToolValue(from); end=ToolValue(to);
            if (start < 0 || end <= start || end > duration + 0.0006) throw new ArgumentException("시작과 끝을 영상 길이 안에서 정해 주세요.");
            end=Math.Min(end,duration);
        }

        private void ToolPlayRange(double start,double end)
        {
            if(toolRangeTimer!=null) toolRangeTimer.Stop();
            int rev=revision;
            UserSeek(start,true);
            var timer=new DispatcherTimer { Interval=TimeSpan.FromMilliseconds(55) };
            toolRangeTimer=timer;
            timer.Tick += (s,e)=> {
                if(closed || revision!=rev || candidateMode || !playing || position < start-0.12) { timer.Stop(); return; }
                if(position>=end-0.025) { timer.Stop(); UserSeek(end,false); }
            };
            timer.Start();
        }

        private void ToolFraming(Panel page)
        {
            var box = ToolSection(page,"화면 비율과 구도");
            var canvas=Values.Get(project,"canvas") as Data;
            var top=ToolRow(box,2);
            var ratio=ToolEnum(top,"화면 비율",new[]{"16:9 가로","9:16 세로","1:1 정사각형","4:3 가로"},
                new[]{"16:9","9:16","1:1","4:3"},ToolText(canvas,"ratio","16:9"));
            var fit=ToolEnum(top,"원본 맞춤",new[]{"전체 보이기","화면 채우기"},new[]{"contain","cover"},ToolText(canvas,"fit","contain"));
            var controls=ToolRow(box,3);
            var zoom=ToolNumber(controls,"확대 (100~300%)",100*Values.Num(canvas,"zoom",1));
            var pan=ToolNumber(controls,"좌우 이동 (-100~100)",100*Values.Num(canvas,"pan",0));
            var blur=ToolNumber(controls,"배경 흐림 (0~30)",Values.Num(canvas,"blur",0));
            ToolButton(ToolActions(box),"구도 적용",()=>ToolEdit(ToolOp("set_canvas","ratio",ToolKey(ratio),"fit",ToolKey(fit),
                "zoom",ToolValue(zoom)/100,"pan",ToolValue(pan)/100,"blur",ToolValue(blur))));
            var shorts=ToolSection(page,"구간 내보내기");
            var times=ToolRow(shorts,2);
            double first=Math.Min(duration,toolRangeStart);
            double last=toolRangeEnd>first?Math.Min(duration,toolRangeEnd):Math.Min(duration,first+60);
            var from=ToolNumber(times,"구간 시작 (초)",first); var to=ToolNumber(times,"구간 끝 (초)",last);
            from.TextChanged += (s,e)=> { double n; if(double.TryParse(from.Text,NumberStyles.Float,CultureInfo.InvariantCulture,out n)) toolRangeStart=n; };
            to.TextChanged += (s,e)=> { double n; if(double.TryParse(to.Text,NumberStyles.Float,CultureInfo.InvariantCulture,out n)) toolRangeEnd=n; };
            var picks=ToolActions(shorts);
            ToolButton(picks,"현재 위치를 시작으로",()=>{ from.Text=ToolFormat(position); return Task.FromResult(true); },duration>0);
            ToolButton(picks,"현재 위치를 끝으로",()=>{ to.Text=ToolFormat(position); return Task.FromResult(true); },duration>0);
            ToolButton(picks,"현재 위치부터 1분",()=>{ from.Text=ToolFormat(position); to.Text=ToolFormat(Math.Min(duration,position+60)); return Task.FromResult(true); },duration>0);
            var actions=ToolActions(shorts);
            ToolButton(actions,"구간 재생",()=>{ double a,b; ToolRange(from,to,duration,out a,out b); ToolPlayRange(a,b); return Task.FromResult(true); },duration>0);
            ToolButton(actions,"이 구간 내보내기",async ()=>{ double a,b; ToolRange(from,to,duration,out a,out b); await ExportRange(a,b); },duration>0);
        }
    }
}
