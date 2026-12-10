using System;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.Wpf;
using Data = System.Collections.Generic.Dictionary<string, object>;
using FilePath = System.IO.Path;

namespace YehyangStudio
{
    internal sealed class WorshipPlayer
    {
        internal const string Host = "yehyang-player.example";
        private readonly Window window;
        private readonly WebView2 view;
        private readonly Data row;
        private readonly string settings;
        private readonly System.Drawing.Rectangle screen;
        private bool closing;

        public event Action<string> Changed;
        public event Action<string> Failed;
        public event Action Closed;

        internal static string RuntimeVersion()
        {
            try { return CoreWebView2Environment.GetAvailableBrowserVersionString(); }
            catch (WebView2RuntimeNotFoundException) { return null; }
        }

        internal static string PageAddress(Data row)
        {
            var text = new System.Text.StringBuilder("https://" + Host + "/player.html?v=");
            text.Append(Uri.EscapeDataString(Values.Str(row, "video")));
            text.Append("&s=").Append(Values.Num(row, "start", 0).ToString("0.###", CultureInfo.InvariantCulture));
            if (Values.Get(row, "end") != null)
                text.Append("&e=").Append(Values.Num(row, "end", 0).ToString("0.###", CultureInfo.InvariantCulture));
            return text.ToString();
        }

        public WorshipPlayer(Data row, System.Drawing.Rectangle screen, string settings)
        {
            this.row = row;
            this.screen = screen;
            this.settings = settings;
            view = new WebView2 { DefaultBackgroundColor = System.Drawing.Color.Black };
            view.CreationProperties = new CoreWebView2CreationProperties
            {
                UserDataFolder = FilePath.Combine(settings, "WebView2"),
                AdditionalBrowserArguments = "--autoplay-policy=no-user-gesture-required"
            };
            window = new Window
            {
                Title = "예배 영상 - " + Values.Str(row, "title"), WindowStyle = WindowStyle.None, ResizeMode = ResizeMode.NoResize,
                Background = Brushes.Black, Topmost = true, WindowStartupLocation = WindowStartupLocation.Manual,
                Width = 640, Height = 360, Content = view
            };
            window.SourceInitialized += (s, e) => FillScreen();
            window.Loaded += async (s, e) => await Begin();
            window.PreviewKeyDown += (s, e) =>
            {
                if (e.Key == Key.Escape) { e.Handled = true; Close(); }
            };
            window.Closed += (s, e) =>
            {
                closing = true;
                view.Dispose();
                if (Closed != null) Closed();
            };
        }

        public void Show() { window.Show(); window.Activate(); }

        public void Close()
        {
            if (closing) return;
            closing = true;
            window.Close();
        }

        public async Task TogglePause()
        {
            if (!closing && view.CoreWebView2 != null) await view.CoreWebView2.ExecuteScriptAsync("window.togglePause()");
        }

        private void FillScreen()
        {
            IntPtr handle = new WindowInteropHelper(window).Handle;
            SetWindowPos(handle, IntPtr.Zero, screen.X, screen.Y, screen.Width, screen.Height, 0x0014);
            window.WindowState = WindowState.Maximized;
        }

        private async Task Begin()
        {
            try
            {
                string site = FilePath.Combine(settings, "worship-player");
                Directory.CreateDirectory(site);
                using (var source = Assembly.GetExecutingAssembly().GetManifestResourceStream("Editor.WorshipPlayer.html"))
                using (var target = new FileStream(FilePath.Combine(site, "player.html"), FileMode.Create, FileAccess.Write))
                    source.CopyTo(target);
                await view.EnsureCoreWebView2Async();
                if (closing) return;
                var web = view.CoreWebView2;
                web.Settings.AreDevToolsEnabled = false;
                web.Settings.AreDefaultContextMenusEnabled = false;
                web.Settings.IsStatusBarEnabled = false;
                web.Settings.IsZoomControlEnabled = false;
                web.SetVirtualHostNameToFolderMapping(Host, site, CoreWebView2HostResourceAccessKind.Deny);
                web.NavigationStarting += (s, e) =>
                {
                    if (!e.Uri.StartsWith("https://" + Host + "/", StringComparison.OrdinalIgnoreCase)) e.Cancel = true;
                };
                web.NewWindowRequested += (s, e) => e.Handled = true;
                web.WebMessageReceived += (s, e) => Receive(e.TryGetWebMessageAsString());
                web.Navigate(PageAddress(row));
            }
            catch (Exception ex)
            {
                if (Failed != null) Failed("예배 영상 화면을 열지 못했습니다. " + ex.Message);
                Close();
            }
        }

        private void Receive(string message)
        {
            var data = new JavaScriptSerializer().DeserializeObject(message ?? "") as Data;
            string kind = Values.Str(data, "event");
            if (kind == "close") Close();
            else if (kind == "open-youtube")
            {
                WorshipDialog.OpenOnYouTube(row);
                Close();
            }
            else if (kind == "error")
            {
                if (Failed != null) Failed(Values.Str(data, "text"));
            }
            else if (Changed != null) Changed(kind);
        }

        [DllImport("user32.dll", SetLastError = true)]
        private static extern bool SetWindowPos(IntPtr window, IntPtr after, int x, int y, int width, int height, uint flags);
    }
}
