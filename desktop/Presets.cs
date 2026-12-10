using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Input;
using Data = System.Collections.Generic.Dictionary<string, object>;

namespace YehyangStudio
{
    internal static class PresetText
    {
        internal static readonly Regex Field = new Regex(@"\{(\w+)\}");
        private static readonly Dictionary<string, string> Names = new Dictionary<string, string>
        {
            { "start_min", "시작 분" }, { "start_sec", "시작 초" }, { "end_min", "끝 분" }, { "end_sec", "끝 초" },
            { "at_min", "넣을 위치 분" }, { "at_sec", "넣을 위치 초" }, { "url", "유튜브 주소" }
        };

        internal static List<Data> Load()
        {
            using (var source = Assembly.GetExecutingAssembly().GetManifestResourceStream("Editor.presets.json"))
            using (var reader = new StreamReader(source, Encoding.UTF8))
                return Values.Rows(new JavaScriptSerializer().DeserializeObject(reader.ReadToEnd()) as Data, "presets");
        }

        internal static string Compose(string template, IDictionary<string, string> values)
        {
            return Field.Replace(template, match =>
            {
                string value;
                values.TryGetValue(match.Groups[1].Value, out value);
                value = (value ?? "").Trim();
                return value.Length == 0 ? "0" : value;
            });
        }

        internal static string Name(string field)
        {
            string name;
            return Names.TryGetValue(field, out name) ? name : field;
        }

        internal static Dictionary<string, string> Defaults(double start, double end, double at)
        {
            var values = new Dictionary<string, string>();
            Split(values, "start", start);
            Split(values, "end", end);
            Split(values, "at", at);
            return values;
        }

        private static void Split(Dictionary<string, string> values, string name, double seconds)
        {
            int whole = (int)Math.Round(Math.Max(0, seconds));
            values[name + "_min"] = (whole / 60).ToString();
            values[name + "_sec"] = (whole % 60).ToString();
        }
    }

    public sealed partial class Editor
    {
        private Data activePreset;
        private readonly Dictionary<string, TextBox> presetBoxes = new Dictionary<string, TextBox>();

        private void SetupPresets()
        {
            var buttons = El<WrapPanel>("PresetButtons");
            foreach (var preset in PresetText.Load())
            {
                var button = new Button { Content = Values.Str(preset, "label"), Margin = new Thickness(0, 0, 5, 5),
                    ToolTip = "누르면 요청 문장이 나오고, 숫자만 바꿔서 보낼 수 있습니다." };
                button.SetResourceReference(FrameworkElement.StyleProperty, "ExampleButton");
                button.Click += (s, e) => OpenPreset(preset);
                buttons.Children.Add(button);
            }
            El<Button>("PresetClose").Click += (s, e) => ClosePreset();
            El<Button>("PresetSend").Click += async (s, e) => await SendPreset();
        }

        private void OpenPreset(Data preset)
        {
            activePreset = preset;
            presetBoxes.Clear();
            var fields = El<WrapPanel>("PresetFields");
            fields.Children.Clear();
            bool blank = Equals(Values.Get(preset, "blank"), true);
            double start = HasRange() ? Math.Min(markIn, markOut) : PlayheadTime();
            double end = HasRange() ? Math.Max(markIn, markOut) : Math.Min(duration, start + 10);
            if (end <= start) end = start + 10;
            var defaults = PresetText.Defaults(start, end, PlayheadTime());
            string[] parts = PresetText.Field.Split(Values.Str(preset, "text"));
            TextBox first = null;
            for (int i = 0; i < parts.Length; i++)
            {
                if (i % 2 == 0)
                {
                    string words = parts[i].Trim();
                    if (words.Length > 0)
                        fields.Children.Add(new TextBlock { Text = words, FontSize = 14, VerticalAlignment = VerticalAlignment.Center,
                            Margin = new Thickness(4, 3, 6, 3), TextWrapping = TextWrapping.Wrap });
                    continue;
                }
                string name = parts[i];
                TextBox box;
                if (name == "url")
                {
                    box = new TextBox { Width = 250, MaxLength = 300, Margin = new Thickness(0, 3, 0, 3) };
                    AutomationProperties.SetName(box, PresetText.Name(name));
                }
                else
                {
                    box = WorshipDialog.NumberBox(name.EndsWith("_sec", StringComparison.Ordinal) ? 2 : 3, PresetText.Name(name));
                    box.Margin = new Thickness(0, 3, 0, 3);
                    string value;
                    if (!blank && defaults.TryGetValue(name, out value)) box.Text = value;
                }
                box.ToolTip = PresetText.Name(name);
                box.TextChanged += (s, e) => UpdateButtons();
                box.PreviewKeyDown += async (s, e) =>
                {
                    if (e.Key != Key.Enter) return;
                    e.Handled = true;
                    await SendPreset();
                };
                presetBoxes[name] = box;
                fields.Children.Add(box);
                if (first == null) first = box;
            }
            El<TextBlock>("PresetTitle").Text = Values.Str(preset, "label");
            El<TextBlock>("PresetNote").Text = blank ? "유튜브 영상 안의 시간을 넣으세요." : "숫자를 바꾼 뒤 보내기를 누르세요.";
            El<Border>("PresetForm").Visibility = Visibility.Visible;
            UpdateButtons();
            if (first != null) first.Focus();
        }

        private void ClosePreset()
        {
            activePreset = null;
            presetBoxes.Clear();
            El<WrapPanel>("PresetFields").Children.Clear();
            El<Border>("PresetForm").Visibility = Visibility.Collapsed;
            UpdateButtons();
        }

        private bool PresetReady()
        {
            TextBox url;
            return activePreset != null && (!presetBoxes.TryGetValue("url", out url) || url.Text.Trim().Length > 0);
        }

        private async Task SendPreset()
        {
            if (busy || !ready || !PresetReady()) return;
            string text = PresetText.Compose(Values.Str(activePreset, "text"), presetBoxes.ToDictionary(pair => pair.Key, pair => pair.Value.Text));
            ClosePreset();
            await SendText(text);
        }
    }
}
