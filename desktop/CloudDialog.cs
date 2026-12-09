using System;
using System.IO;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using Data = System.Collections.Generic.Dictionary<string, object>;
using FilePath = System.IO.Path;

namespace YehyangStudio
{
    internal static class CloudKeyStore
    {
        internal const string ConfigFile = "cloud-chat.json", KeyFile = "cloud-chat.key";
        internal static readonly string[] Providers = { "openai", "gemini" };
        internal static readonly string[] DefaultModels = { "gpt-6-luna", "gemini-3.5-flash-lite" };
        internal static readonly string[] KeyPrefixes = { "sk-", "AIza" };
        internal static readonly Regex KeyText = new Regex(@"^[\x21-\x7e]{8,512}$");
        internal static readonly Regex ModelText = new Regex(@"^[A-Za-z0-9][A-Za-z0-9_.\-]{0,63}$");
        private const string Entropy = "YehyangStudio cloud chat key v1 ";

        internal static bool HasKey(string folder)
        {
            return File.Exists(FilePath.Combine(folder, KeyFile));
        }

        internal static Data Read(string folder)
        {
            string path = FilePath.Combine(folder, ConfigFile);
            if (!File.Exists(path)) return null;
            return new JavaScriptSerializer().DeserializeObject(File.ReadAllText(path, Encoding.UTF8)) as Data;
        }

        internal static void Save(string folder, string provider, string model, string key)
        {
            Directory.CreateDirectory(folder);
            string config = new JavaScriptSerializer().Serialize(Values.Fields("provider", provider, "model", model));
            Replace(FilePath.Combine(folder, ConfigFile), new UTF8Encoding(false).GetBytes(config));
            if (key != null)
                Replace(FilePath.Combine(folder, KeyFile),
                    ProtectedData.Protect(Encoding.UTF8.GetBytes(key), Encoding.UTF8.GetBytes(Entropy + provider),
                        DataProtectionScope.CurrentUser));
        }

        internal static void Delete(string folder)
        {
            foreach (string name in new[] { KeyFile, ConfigFile })
            {
                string path = FilePath.Combine(folder, name);
                if (File.Exists(path)) File.Delete(path);
            }
        }

        private static void Replace(string path, byte[] bytes)
        {
            string temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
            File.WriteAllBytes(temporary, bytes);
            if (File.Exists(path)) File.Replace(temporary, path, null);
            else File.Move(temporary, path);
        }
    }

    internal sealed class CloudDialog
    {
        public readonly Window Window;
        internal readonly RadioButton OpenAI, Gemini;
        internal readonly TextBox Model;
        internal readonly PasswordBox Key;
        internal readonly TextBlock Status, Validation;
        internal readonly Button Save, Delete;
        private readonly string folder;
        private string storedProvider = "";

        public CloudDialog(Window owner, string settings)
        {
            folder = settings;
            Window = new Window { Title = "인터넷 AI 설정", Width = 500, SizeToContent = SizeToContent.Height,
                WindowStartupLocation = WindowStartupLocation.CenterOwner, ResizeMode = ResizeMode.NoResize, ShowInTaskbar = false };
            StudioDialog.Apply(Window, owner);
            var body = new StackPanel { Margin = new Thickness(23, 20, 23, 12) };
            body.Children.Add(new TextBlock { Text = "인터넷 AI 설정", FontWeight = FontWeights.SemiBold, FontSize = 23 });
            body.Children.Add(Muted("채팅 요청을 인터넷 AI로 처리합니다. 키가 없거나 인터넷이 안 되면 PC의 AI를 씁니다.", 3, 10));
            body.Children.Add(Muted("키를 저장하면 채팅 요청 글(최근 요청 일부 포함), 장면·음악·자막 수, 재생 위치, "
                + "선택 중인 장면 번호가 고른 회사로 전송됩니다. 영상·사진·음악 파일과 파일 위치는 보내지 않습니다.", 0, 14));
            OpenAI = new RadioButton { Content = "OpenAI (GPT)", GroupName = "CloudProvider", Margin = new Thickness(0, 0, 18, 0) };
            Gemini = new RadioButton { Content = "Google (Gemini)", GroupName = "CloudProvider" };
            var providers = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 5, 0, 12) };
            providers.Children.Add(OpenAI);
            providers.Children.Add(Gemini);
            Model = new TextBox { Margin = new Thickness(0, 5, 0, 12) };
            Key = new PasswordBox { Margin = new Thickness(0, 5, 0, 6) };
            Status = Muted("", 2, 0);
            Validation = new TextBlock { TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 5, 0, 0) };
            Validation.SetResourceReference(TextBlock.ForegroundProperty, "Accent");
            foreach (UIElement part in new UIElement[] { Caption("회사"), providers, Caption("모델"), Model,
                                                         Caption("API 키"), Key, Status, Validation })
                body.Children.Add(part);

            Delete = new Button { Content = "키 삭제", HorizontalAlignment = HorizontalAlignment.Left };
            var close = new Button { Content = "닫기", IsCancel = true, Margin = new Thickness(4, 0, 8, 0) };
            Save = new Button { Content = "저장", IsDefault = true };
            Save.SetResourceReference(FrameworkElement.StyleProperty, "AccentButton");
            var buttons = new Grid();
            buttons.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            buttons.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            buttons.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            Grid.SetColumn(close, 1);
            Grid.SetColumn(Save, 2);
            buttons.Children.Add(Delete);
            buttons.Children.Add(close);
            buttons.Children.Add(Save);
            var footer = new Border { BorderThickness = new Thickness(0, 1, 0, 0), Padding = new Thickness(20, 12, 20, 12), Child = buttons };
            footer.SetResourceReference(Border.BackgroundProperty, "WindowBase");
            footer.SetResourceReference(Border.BorderBrushProperty, "Line");
            var layout = new DockPanel();
            DockPanel.SetDock(footer, Dock.Bottom);
            layout.Children.Add(footer);
            layout.Children.Add(body);
            Window.Content = layout;

            string problem = Load();
            OpenAI.Checked += (s, e) => ProviderChanged();
            Gemini.Checked += (s, e) => ProviderChanged();
            Model.TextChanged += (s, e) => Refresh("");
            Key.PasswordChanged += (s, e) => Refresh("");
            Save.Click += (s, e) => SaveSettings();
            Delete.Click += (s, e) => DeleteSettings();
            Refresh(problem);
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

        private int Provider
        {
            get { return Gemini.IsChecked == true ? 1 : 0; }
        }

        private string Load()
        {
            Data config = null;
            string problem = "";
            try { config = CloudKeyStore.Read(folder); }
            catch (ArgumentException) { problem = "저장된 설정을 읽지 못했습니다. 다시 저장해 주세요."; }
            storedProvider = Values.Str(config, "provider");
            int provider = Math.Max(0, Array.IndexOf(CloudKeyStore.Providers, storedProvider));
            (provider == 1 ? Gemini : OpenAI).IsChecked = true;
            string model = Values.Str(config, "model");
            Model.Text = model.Length > 0 ? model : CloudKeyStore.DefaultModels[provider];
            return problem;
        }

        private void ProviderChanged()
        {
            string model = Model.Text.Trim();
            if (model.Length == 0 || model == CloudKeyStore.DefaultModels[1 - Provider])
                Model.Text = CloudKeyStore.DefaultModels[Provider];
            Refresh("");
        }

        private string Problem()
        {
            string key = Key.Password.Trim();
            if (key.Length > 0 && !CloudKeyStore.KeyText.IsMatch(key)) return "키는 공백 없는 영문, 숫자, 기호 8~512자입니다.";
            int owner = Array.FindIndex(CloudKeyStore.KeyPrefixes, prefix => key.StartsWith(prefix, StringComparison.Ordinal));
            if (owner >= 0 && owner != Provider)
            {
                object company = (owner == 1 ? Gemini : OpenAI).Content;
                return "이 키는 " + company + " 키입니다. 회사를 " + company + "로 고르세요.";
            }
            if (!CloudKeyStore.ModelText.IsMatch(Model.Text.Trim())) return "모델 이름을 확인해 주세요.";
            if (key.Length == 0 && (!CloudKeyStore.HasKey(folder) || CloudKeyStore.Providers[Provider] != storedProvider))
                return "고른 회사의 API 키를 넣어 주세요.";
            return "";
        }

        private void Refresh(string problem)
        {
            bool stored = CloudKeyStore.HasKey(folder);
            Status.Text = stored
                ? "저장된 키가 있습니다. 채팅은 인터넷 AI를 먼저 씁니다. 키를 바꾸려면 새 키를 넣으세요."
                : "저장된 키가 없습니다. 채팅은 PC의 AI만 씁니다.";
            Delete.IsEnabled = stored;
            string error = Problem();
            Save.IsEnabled = error.Length == 0;
            Validation.Text = problem.Length > 0 ? problem : Key.Password.Length > 0 || stored ? error : "";
        }

        private void SaveSettings()
        {
            if (Problem().Length > 0) return;
            string key = Key.Password.Trim();
            try { CloudKeyStore.Save(folder, CloudKeyStore.Providers[Provider], Model.Text.Trim(), key.Length > 0 ? key : null); }
            catch (IOException ex) { Validation.Text = "저장하지 못했습니다. " + ex.Message; return; }
            catch (UnauthorizedAccessException ex) { Validation.Text = "저장하지 못했습니다. " + ex.Message; return; }
            catch (CryptographicException ex) { Validation.Text = "키를 보호하지 못했습니다. " + ex.Message; return; }
            storedProvider = CloudKeyStore.Providers[Provider];
            Key.Password = "";
            Refresh("저장했습니다.");
        }

        private void DeleteSettings()
        {
            try { CloudKeyStore.Delete(folder); }
            catch (IOException ex) { Validation.Text = "삭제하지 못했습니다. " + ex.Message; return; }
            catch (UnauthorizedAccessException ex) { Validation.Text = "삭제하지 못했습니다. " + ex.Message; return; }
            Key.Password = "";
            Refresh("키를 삭제했습니다. 이제 채팅은 PC의 AI만 씁니다.");
        }
    }
}
