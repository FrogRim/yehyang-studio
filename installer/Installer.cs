using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8")]
[assembly: AssemblyTitle("예향Studio 설치")]
[assembly: AssemblyProduct("예향Studio")]
[assembly: AssemblyVersion("0.4.0.0")]

namespace YehyangStudio.Setup
{
    public sealed class Manifest
    {
        public int schema { get; set; }
        public string version { get; set; }
        public string entry { get; set; }
        public string repository { get; set; }
        public Asset[] assets { get; set; }
    }

    public sealed class Asset
    {
        public string id { get; set; }
        public string kind { get; set; }
        public string url { get; set; }
        public string sha256 { get; set; }
        public long size { get; set; }
        public string target { get; set; }
        public Dictionary<string, string> files { get; set; }
    }

    public sealed class Current
    {
        public string version { get; set; }
        public string entry { get; set; }
        public string manifest { get; set; }
        public string offlineDirectory { get; set; }
    }

    public sealed class Installed
    {
        public string manifestSha256 { get; set; }
        public Dictionary<string, string> files { get; set; }
    }

    public sealed class Options
    {
        public const string DefaultManifest = "https://github.com/FrogRim/yehyang-studio/releases/latest/download/install-manifest.json";
        public string Manifest;
        public string Root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "YehyangStudio");
        public string OfflineDirectory;
        public string Log;
        public bool Quiet;
        public bool NoShortcuts;
        public bool Update;

        public static Options Parse(string[] args)
        {
            var value = new Options();
            for (int i = 0; i < args.Length; i++)
            {
                string key = args[i];
                if (key == "--quiet") value.Quiet = true;
                else if (key == "--no-shortcuts") value.NoShortcuts = true;
                else if (key == "--update") value.Update = true;
                else if (key == "--manifest" || key == "--root" || key == "--offline-dir" || key == "--log")
                {
                    if (++i >= args.Length) throw new ArgumentException("설치 옵션의 값이 없습니다. " + key);
                    if (key == "--manifest") value.Manifest = args[i];
                    else if (key == "--root") value.Root = args[i];
                    else if (key == "--offline-dir") value.OfflineDirectory = args[i];
                    else value.Log = args[i];
                }
                else throw new ArgumentException("알 수 없는 설치 옵션입니다. " + key);
            }
            value.Root = Path.GetFullPath(value.Root).TrimEnd(Path.DirectorySeparatorChar);
            if (value.Root.Length <= Path.GetPathRoot(value.Root).Length)
                throw new ArgumentException("드라이브 전체를 설치 폴더로 사용할 수 없습니다.");
            if (value.OfflineDirectory != null) value.OfflineDirectory = Path.GetFullPath(value.OfflineDirectory);
            if (value.Manifest != null && !OnWeb(value.Manifest)) value.Manifest = Path.GetFullPath(value.Manifest);
            return value;
        }

        public static bool OnWeb(string address)
        {
            Uri uri;
            return Uri.TryCreate(address, UriKind.Absolute, out uri) && (uri.Scheme == "https" || uri.Scheme == "http");
        }
    }

    public sealed class Status
    {
        public string Text;
        public double Fraction;
        public Status(string text, double fraction) { Text = text; Fraction = fraction; }
    }

    public sealed class Engine
    {
        private readonly Options options;
        private readonly Action<Status> progress;
        private readonly CancellationToken cancellation;
        private readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 4 * 1024 * 1024 };
        private readonly object logLock = new object();
        private string logPath;
        private string manifestSource;
        private string offlineDirectory;
        private long expanded;
        private const long MaxExpanded = 12L * 1024 * 1024 * 1024;
        private static readonly Regex HashPattern = new Regex("^[0-9a-f]{64}$", RegexOptions.CultureInvariant);
        private static readonly Regex VersionPattern = new Regex("^[0-9]+\\.[0-9]+\\.[0-9]+(?:-[A-Za-z0-9.-]+)?$", RegexOptions.CultureInvariant);
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool CreateHardLink(string newName, string existingName, IntPtr attributes);

        [DllImport("kernel32.dll")]
        private static extern IntPtr GetCurrentProcess();

        [DllImport("kernel32.dll", SetLastError = true)]
        [return: MarshalAs(UnmanagedType.Bool)]
        private static extern bool SetPriorityClass(IntPtr process, uint priority);

        private const uint IdlePriorityClass = 0x00000040;
        private const uint ProcessModeBackgroundBegin = 0x00100000;

        public Engine(Options value, Action<Status> report, CancellationToken token)
        {
            options = value;
            progress = report ?? delegate { };
            cancellation = token;
            logPath = value.Log;
        }

        public static string Hash(string path)
        {
            using (var file = File.OpenRead(path))
            using (var hash = SHA256.Create())
                return BitConverter.ToString(hash.ComputeHash(file)).Replace("-", "").ToLowerInvariant();
        }

        public void Log(string text)
        {
            lock (logLock)
            {
                if (logPath != null)
                {
                    string parent = Path.GetDirectoryName(Path.GetFullPath(logPath));
                    EnsurePlain(parent);
                    Directory.CreateDirectory(parent);
                    EnsurePlain(logPath);
                    File.AppendAllText(logPath, DateTime.UtcNow.ToString("o") + " " + text + Environment.NewLine, Utf8);
                }
            }
        }

        public static void EnsurePlain(string path)
        {
            for (string item = Path.GetFullPath(path); item != null; item = Path.GetDirectoryName(item))
            {
                if ((File.Exists(item) || Directory.Exists(item)) && (File.GetAttributes(item) & FileAttributes.ReparsePoint) != 0)
                    throw new IOException("연결된 폴더나 파일에는 설치할 수 없습니다. " + item);
            }
        }

        public static string Relative(string name)
        {
            if (string.IsNullOrWhiteSpace(name) || name.IndexOf('\\') >= 0 || name.StartsWith("/", StringComparison.Ordinal))
                throw new InvalidDataException("잘못된 파일 경로입니다. " + name);
            string[] parts = name.Split('/');
            foreach (string part in parts)
            {
                if (part.Length == 0 || part == "." || part == ".." || part.EndsWith(".", StringComparison.Ordinal)
                    || part.EndsWith(" ", StringComparison.Ordinal) || part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0
                    || Regex.IsMatch(part, "^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\\.|$)", RegexOptions.IgnoreCase | RegexOptions.CultureInvariant))
                    throw new InvalidDataException("잘못된 파일 경로입니다. " + name);
            }
            return string.Join("/", parts);
        }

        private static string Below(string root, string relative)
        {
            string result = Path.GetFullPath(Path.Combine(root, Relative(relative).Replace('/', Path.DirectorySeparatorChar)));
            if (!result.StartsWith(Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("설치 폴더 밖의 파일 경로입니다.");
            EnsurePlain(result);
            return result;
        }

        private static Uri SecureUrl(string text)
        {
            Uri uri;
            if (!Uri.TryCreate(text, UriKind.Absolute, out uri) || uri.Scheme != "https" || uri.UserInfo.Length != 0 || uri.Fragment.Length != 0)
                throw new InvalidDataException("안전한 다운로드 주소가 아닙니다.");
            return uri;
        }

        private HttpWebResponse Open(string address)
        {
            Uri url = SecureUrl(address);
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12;
            for (int redirects = 0; redirects < 8; redirects++)
            {
                cancellation.ThrowIfCancellationRequested();
                var request = (HttpWebRequest)WebRequest.Create(url);
                request.AllowAutoRedirect = false;
                request.Timeout = 30000;
                request.ReadWriteTimeout = 30000;
                request.UserAgent = "YehyangStudio-Setup/0.4.0";
                var response = (HttpWebResponse)request.GetResponse();
                int status = (int)response.StatusCode;
                if (status >= 300 && status <= 399)
                {
                    string location = response.Headers[HttpResponseHeader.Location];
                    response.Dispose();
                    if (string.IsNullOrEmpty(location)) throw new IOException("다운로드 위치를 찾지 못했습니다.");
                    url = SecureUrl(new Uri(url, location).AbsoluteUri);
                    continue;
                }
                if (status != 200) { response.Dispose(); throw new IOException("다운로드 응답이 올바르지 않습니다. " + status); }
                return response;
            }
            throw new IOException("다운로드 주소가 너무 여러 번 바뀌었습니다.");
        }

        private string ReadManifest()
        {
            if (Options.OnWeb(manifestSource))
            {
                using (var response = Open(manifestSource))
                using (var source = response.GetResponseStream())
                using (var buffer = new MemoryStream())
                {
                    var block = new byte[65536];
                    int count;
                    while ((count = source.Read(block, 0, block.Length)) != 0)
                    {
                        cancellation.ThrowIfCancellationRequested();
                        if (buffer.Length + count > 4 * 1024 * 1024) throw new InvalidDataException("설치 목록이 너무 큽니다.");
                        buffer.Write(block, 0, count);
                    }
                    return Utf8.GetString(buffer.ToArray()).TrimStart('\ufeff');
                }
            }
            var file = new FileInfo(manifestSource);
            if (!file.Exists || file.Length > 4 * 1024 * 1024) throw new InvalidDataException("설치 목록을 읽을 수 없습니다.");
            return File.ReadAllText(file.FullName, Utf8).TrimStart('\ufeff');
        }

        private Manifest Validate(string body)
        {
            Manifest manifest = json.Deserialize<Manifest>(body);
            if (manifest == null || manifest.schema != 1 || manifest.repository != "FrogRim/yehyang-studio"
                || manifest.version == null || !VersionPattern.IsMatch(manifest.version) || manifest.version.Length > 80
                || manifest.assets == null || manifest.assets.Length == 0 || manifest.assets.Length > 30)
                throw new InvalidDataException("지원하지 않는 설치 목록입니다.");
            Relative(manifest.entry);
            var ids = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
            foreach (Asset asset in manifest.assets)
            {
                if (asset == null || string.IsNullOrEmpty(asset.id) || !ids.Add(asset.id) || asset.sha256 == null
                    || !HashPattern.IsMatch(asset.sha256) || asset.size <= 0 || asset.size > 10L * 1024 * 1024 * 1024)
                    throw new InvalidDataException("설치 파일 정보가 올바르지 않습니다.");
                SecureUrl(asset.url);
                if (asset.kind == "file") Relative(asset.target);
                else if (asset.kind == "zip")
                {
                    if (asset.files != null)
                    {
                        if (asset.files.Count == 0) throw new InvalidDataException("압축 파일에서 꺼낼 파일이 없습니다.");
                        foreach (var pair in asset.files) { Relative(pair.Key); Relative(pair.Value); }
                    }
                }
                else throw new InvalidDataException("알 수 없는 설치 파일 종류입니다.");
            }
            if (!manifest.assets.Any(a => a.id == "core" && a.kind == "zip")) throw new InvalidDataException("편집기 설치 파일이 없습니다.");
            return manifest;
        }

        private void Copy(Stream source, Stream target, long expected, string text, double baseProgress, double portion)
        {
            long total = 0;
            var bytes = new byte[1024 * 1024];
            var clock = Stopwatch.StartNew();
            int count;
            while ((count = source.Read(bytes, 0, bytes.Length)) != 0)
            {
                cancellation.ThrowIfCancellationRequested();
                total += count;
                if (total > expected) throw new InvalidDataException("파일 크기가 설치 목록과 다릅니다.");
                target.Write(bytes, 0, count);
                if (clock.ElapsedMilliseconds >= 200)
                {
                    progress(new Status(text + "  " + (total / 1048576.0).ToString("N0") + " / " + (expected / 1048576.0).ToString("N0") + " MB", baseProgress + portion * total / expected));
                    clock.Restart();
                }
            }
            if (total != expected) throw new InvalidDataException("파일을 모두 받지 못했습니다.");
        }

        private string Cached(Asset asset, double start, double portion)
        {
            string path = Below(options.Root, "cache/" + asset.sha256);
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            if (File.Exists(path))
            {
                progress(new Status("이미 받은 파일을 확인하고 있습니다.", start));
                if (new FileInfo(path).Length == asset.size && Hash(path) == asset.sha256)
                {
                    Log("CACHE_REUSED " + asset.id + " " + asset.sha256);
                    return path;
                }
                throw new InvalidDataException("보관된 파일이 손상되었습니다. 기존 편집기는 그대로 두었습니다. " + path);
            }
            string partial = path + ".partial-" + Guid.NewGuid().ToString("N");
            try
            {
                string offline = null;
                if (offlineDirectory != null)
                {
                    offline = Path.Combine(offlineDirectory, asset.sha256);
                    if (!File.Exists(offline)) offline = Path.Combine(offlineDirectory, Uri.UnescapeDataString(new Uri(asset.url).Segments.Last()));
                    if (!File.Exists(offline)) throw new FileNotFoundException("설치 파일이 없습니다.", offline);
                }
                using (var output = new FileStream(partial, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                {
                    if (offline != null)
                    {
                        using (var source = File.OpenRead(offline)) Copy(source, output, asset.size, "설치 파일을 준비하고 있습니다.", start, portion);
                    }
                    else
                    {
                        using (var response = Open(asset.url))
                        using (var source = response.GetResponseStream()) Copy(source, output, asset.size, "설치 파일을 받고 있습니다.", start, portion);
                    }
                    output.Flush(true);
                }
                cancellation.ThrowIfCancellationRequested();
                if (Hash(partial) != asset.sha256) throw new InvalidDataException("다운로드한 파일이 원본과 다릅니다. 설치를 중단했습니다.");
                File.Move(partial, path);
                Log("CACHE_ADDED " + asset.id + " " + asset.sha256);
                return path;
            }
            finally { if (File.Exists(partial)) File.Delete(partial); }
        }

        private void Extract(Asset asset, string cached, string stage, Dictionary<string, string> installed, double position)
        {
            if (asset.kind == "file")
            {
                string destination = Below(stage, asset.target);
                if (installed.ContainsKey(asset.target)) throw new InvalidDataException("설치 파일 경로가 겹칩니다. " + asset.target);
                Directory.CreateDirectory(Path.GetDirectoryName(destination));
                if (!CreateHardLink(destination, cached, IntPtr.Zero)) File.Copy(cached, destination, false);
                installed.Add(asset.target, asset.sha256);
                return;
            }
            using (var archive = ZipFile.OpenRead(cached))
            {
                var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                var extracted = new HashSet<string>(StringComparer.Ordinal);
                foreach (var entry in archive.Entries)
                {
                    cancellation.ThrowIfCancellationRequested();
                    string name = entry.FullName;
                    bool directory = name.EndsWith("/", StringComparison.Ordinal);
                    Relative(directory ? name.TrimEnd('/') : name);
                    if (!seen.Add(name.TrimEnd('/'))) throw new InvalidDataException("압축 파일에 같은 경로가 두 번 있습니다.");
                    if (((entry.ExternalAttributes >> 16) & 0xF000) == 0xA000) throw new InvalidDataException("압축 파일의 연결 경로는 지원하지 않습니다.");
                    if (directory) continue;
                    string target = name;
                    if (asset.files != null && !asset.files.TryGetValue(name, out target)) continue;
                    Relative(target);
                    if (installed.ContainsKey(target)) throw new InvalidDataException("설치 파일 경로가 겹칩니다. " + target);
                    expanded += entry.Length;
                    if (entry.Length < 0 || expanded > MaxExpanded) throw new InvalidDataException("압축을 푼 파일이 너무 큽니다.");
                    string destination = Below(stage, target);
                    Directory.CreateDirectory(Path.GetDirectoryName(destination));
                    using (var source = entry.Open())
                    using (var output = new FileStream(destination, FileMode.CreateNew, FileAccess.Write, FileShare.None))
                        Copy(source, output, entry.Length, "프로그램을 설치하고 있습니다.", position, 0);
                    installed.Add(target, Hash(destination));
                    extracted.Add(name);
                }
                if (asset.files != null && asset.files.Keys.Any(key => !extracted.Contains(key)))
                    throw new InvalidDataException("압축 파일에 필요한 파일이 없습니다.");
            }
        }

        private static void AtomicText(string path, string content)
        {
            EnsurePlain(path);
            string temporary = path + ".new-" + Guid.NewGuid().ToString("N");
            try
            {
                File.WriteAllText(temporary, content, Utf8);
                if (File.Exists(path)) File.Replace(temporary, path, null);
                else File.Move(temporary, path);
            }
            finally { if (File.Exists(temporary)) File.Delete(temporary); }
        }

        private void Shortcuts(string destination, string entry)
        {
            if (options.NoShortcuts) return;
            string target = Below(destination, entry);
            foreach (string folder in new[] { Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), Environment.GetFolderPath(Environment.SpecialFolder.Programs) })
            {
                string path = Path.Combine(folder, "예향Studio.lnk");
                if (!options.Update || ShortcutPointsInto(path, options.Root)) CreateShortcut(target, destination, path);
            }
        }

        internal static bool ShortcutPointsInto(string path, string root)
        {
            if (!File.Exists(path)) return false;
            object shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell", true));
            try
            {
                object shortcut = shell.GetType().InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { path });
                try
                {
                    string target = Convert.ToString(shortcut.GetType().InvokeMember("TargetPath", BindingFlags.GetProperty, null, shortcut, null));
                    return target.StartsWith(Path.GetFullPath(root).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase);
                }
                finally { Marshal.FinalReleaseComObject(shortcut); }
            }
            finally { Marshal.FinalReleaseComObject(shell); }
        }

        internal static void CreateShortcut(string target, string destination, string path)
        {
            EnsurePlain(path);
            string folder = Path.GetDirectoryName(path);
            Directory.CreateDirectory(folder);
            object shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell", true));
            try
            {
                string temporary = Path.Combine(folder, "YehyangStudio-" + Guid.NewGuid().ToString("N") + ".lnk");
                object shortcut = null;
                try
                {
                    shortcut = shell.GetType().InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { temporary });
                    Type type = shortcut.GetType();
                    type.InvokeMember("TargetPath", BindingFlags.SetProperty, null, shortcut, new object[] { target });
                    type.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, shortcut, new object[] { destination });
                    type.InvokeMember("Description", BindingFlags.SetProperty, null, shortcut, new object[] { "예향Studio 영상 편집기" });
                    type.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
                    if (File.Exists(path)) File.Replace(temporary, path, null);
                    else File.Move(temporary, path);
                }
                finally
                {
                    if (shortcut != null) Marshal.FinalReleaseComObject(shortcut);
                    if (File.Exists(temporary)) File.Delete(temporary);
                }
            }
            finally { Marshal.FinalReleaseComObject(shell); }
        }

        private bool VerifyInstalled(string destination, string manifestHash)
        {
            string record = Below(destination, "installed-files.json");
            if (!File.Exists(record)) return false;
            Installed info = json.Deserialize<Installed>(File.ReadAllText(record, Utf8));
            if (info == null || info.manifestSha256 != manifestHash || info.files == null || info.files.Count == 0) return false;
            foreach (var file in info.files)
            {
                cancellation.ThrowIfCancellationRequested();
                string path = Below(destination, file.Key);
                if (!File.Exists(path) || Hash(path) != file.Value) return false;
            }
            return true;
        }

        public string Install()
        {
            EnsurePlain(options.Root);
            Directory.CreateDirectory(options.Root);
            if (logPath == null) logPath = Below(options.Root, "install.log");
            // Windows resets the priority class to normal when a process enters background mode, so the idle class is set after it.
            if (options.Quiet && options.Update && !(SetPriorityClass(GetCurrentProcess(), ProcessModeBackgroundBegin)
                && SetPriorityClass(GetCurrentProcess(), IdlePriorityClass)))
                Log("BACKGROUND_MODE_UNAVAILABLE " + Marshal.GetLastWin32Error());
            string lockPath = Below(options.Root, ".install.lock");
            using (var installLock = new FileStream(lockPath, FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None))
            {
                string pointer = Below(options.Root, "current.json");
                Current current = File.Exists(pointer) ? json.Deserialize<Current>(File.ReadAllText(pointer, Utf8)) : null;
                bool remembered = options.Update && options.Manifest == null && options.OfflineDirectory == null && current != null;
                string chosenManifest = options.Manifest ?? (remembered ? current.manifest : null);
                offlineDirectory = options.OfflineDirectory ?? (remembered ? current.offlineDirectory : null);
                manifestSource = chosenManifest ?? Options.DefaultManifest;
                Log("START " + manifestSource);
                progress(new Status("설치할 버전을 확인하고 있습니다.", 0));
                string body = ReadManifest();
                Manifest manifest = Validate(body);
                string manifestHash;
                using (var sha = SHA256.Create()) manifestHash = BitConverter.ToString(sha.ComputeHash(Utf8.GetBytes(body))).Replace("-", "").ToLowerInvariant();
                Version existingVersion, incomingVersion;
                if (current != null && current.version != null && Version.TryParse(current.version.Split('-')[0], out existingVersion)
                    && Version.TryParse(manifest.version.Split('-')[0], out incomingVersion))
                {
                    if (options.Update && incomingVersion <= existingVersion)
                    {
                        Log("UP_TO_DATE " + current.version);
                        progress(new Status("설치된 버전: " + current.version, 1));
                        return null;
                    }
                    if (existingVersion > incomingVersion) throw new InvalidOperationException("이미 더 최신 버전이 설치되어 있습니다.");
                }
                string destination = Below(options.Root, "versions/" + manifest.version);
                Directory.CreateDirectory(Path.GetDirectoryName(destination));
                string stage = Below(options.Root, "staging/" + Guid.NewGuid().ToString("N"));
                bool moved = false;
                try
                {
                    if (Directory.Exists(destination))
                    {
                        progress(new Status("설치된 프로그램을 확인하고 있습니다.", 0.5));
                        if (!VerifyInstalled(destination, manifestHash))
                            throw new InvalidDataException("같은 버전의 설치 내용이 다릅니다. 기존 파일을 덮어쓰지 않았습니다.");
                        Log("VERSION_REUSED " + manifest.version);
                    }
                    else
                    {
                        Directory.CreateDirectory(stage);
                        var files = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
                        double total = manifest.assets.Sum(a => (double)a.size);
                        double completed = 0;
                        foreach (Asset asset in manifest.assets)
                        {
                            cancellation.ThrowIfCancellationRequested();
                            string cache = Cached(asset, completed / total * 0.9, asset.size / total * 0.9);
                            Extract(asset, cache, stage, files, (completed + asset.size) / total * 0.9);
                            completed += asset.size;
                        }
                        if (!File.Exists(Below(stage, manifest.entry))) throw new InvalidDataException("편집기 실행 파일이 없습니다.");
                        if (files.ContainsKey("installed-files.json") || files.ContainsKey("installer-manifest.json"))
                            throw new InvalidDataException("설치 목록의 예약된 파일 이름입니다.");
                        string setup = Below(stage, "YehyangStudio-Setup.exe");
                        if (!File.Exists(setup))
                        {
                            File.Copy(Assembly.GetExecutingAssembly().Location, setup, false);
                            files.Add("YehyangStudio-Setup.exe", Hash(setup));
                        }
                        File.WriteAllText(Below(stage, "installer-manifest.json"), body, Utf8);
                        files.Add("installer-manifest.json", Hash(Below(stage, "installer-manifest.json")));
                        File.WriteAllText(Below(stage, "installed-files.json"), json.Serialize(new Installed { manifestSha256 = manifestHash, files = files }), Utf8);
                        cancellation.ThrowIfCancellationRequested();
                        Directory.Move(stage, destination);
                        moved = true;
                    }
                    cancellation.ThrowIfCancellationRequested();
                    AtomicText(pointer, json.Serialize(new Current { version = manifest.version, entry = manifest.entry, manifest = chosenManifest, offlineDirectory = offlineDirectory }));
                    try { Shortcuts(destination, manifest.entry); }
                    catch (Exception ex) { Log("SHORTCUT_WARNING " + ex); progress(new Status("설치는 끝났습니다. 바로가기는 만들지 못했습니다.", 1)); }
                    Log("PASS installed " + manifest.version + " " + destination);
                    progress(new Status("예향Studio " + manifest.version + " 설치를 마쳤습니다.", 1));
                    return Below(destination, manifest.entry);
                }
                finally
                {
                    if (!moved && Directory.Exists(stage))
                    {
                        EnsurePlain(stage);
                        foreach (string path in Directory.GetFileSystemEntries(stage, "*", SearchOption.AllDirectories)) EnsurePlain(path);
                        Directory.Delete(stage, true);
                    }
                }
            }
        }
    }

    internal sealed class SetupWindow : Window
    {
        private readonly Options options;
        private readonly TextBlock detail;
        private readonly TextBlock status;
        private readonly ProgressBar bar;
        private readonly Button action;
        private readonly Button cancel;
        private CancellationTokenSource cancellation;
        private bool busy;
        private bool closeRequested;
        private string installed;

        internal SetupWindow(Options value)
        {
            options = value;
            Title = "예향Studio 설치";
            Width = 580; Height = 380; MinWidth = 540; MinHeight = 380;
            ResizeMode = ResizeMode.NoResize;
            WindowStartupLocation = WindowStartupLocation.CenterScreen;
            FontFamily = new FontFamily("Malgun Gothic");
            Background = Brush("#191919"); Foreground = Brush("#EEEEEE");
            var panel = new Grid { Margin = new Thickness(30) };
            panel.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            panel.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            panel.RowDefinitions.Add(new RowDefinition());
            panel.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            panel.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            panel.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            var title = new TextBlock { Text = "예향Studio", FontSize = 27, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 0, 18) };
            panel.Children.Add(title);
            detail = new TextBlock { Text = options.Update ? "새 버전을 확인하고 설치합니다.\n이미 받은 AI 모델과 편집 프로젝트는 그대로 둡니다." : "영상과 사진을 불러오고, 말로 편집하세요.\n처음 설치할 때 약 4GB를 받습니다.\n설치가 끝나면 인터넷 없이 편집할 수 있습니다.", FontSize = 14, LineHeight = 23, TextWrapping = TextWrapping.Wrap, Foreground = Brush("#C7C7C7") };
            Grid.SetRow(detail, 1); panel.Children.Add(detail);
            status = new TextBlock { Text = "이 PC의 사용자 폴더에 설치합니다.", FontSize = 12, TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 10), Foreground = Brush("#BBBBBB") };
            Grid.SetRow(status, 3); panel.Children.Add(status);
            bar = new ProgressBar { Minimum = 0, Maximum = 1, Height = 5, Foreground = Brush("#F0B965"), Background = Brush("#363636"), BorderThickness = new Thickness(0), Margin = new Thickness(0, 0, 0, 22) };
            Grid.SetRow(bar, 4); panel.Children.Add(bar);
            var buttons = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
            cancel = new Button { Content = "닫기", MinWidth = 78, Height = 34, Margin = new Thickness(0, 0, 10, 0), Background = Brush("#303030"), Foreground = Brush("#EEEEEE"), BorderThickness = new Thickness(0) };
            cancel.Click += delegate { Close(); };
            action = new Button { Content = options.Update ? "업데이트 확인" : "설치", MinWidth = 110, Height = 34, Background = Brush("#F0B965"), Foreground = Brush("#241A0D"), BorderThickness = new Thickness(0), FontWeight = FontWeights.SemiBold };
            action.Click += async delegate { await Start(); };
            buttons.Children.Add(cancel); buttons.Children.Add(action);
            Grid.SetRow(buttons, 5); panel.Children.Add(buttons);
            Content = panel;
            Closing += delegate(object sender, System.ComponentModel.CancelEventArgs args)
            {
                if (busy) { args.Cancel = true; closeRequested = true; cancellation.Cancel(); status.Text = "설치를 중단하고 있습니다. 기존 편집기는 그대로 둡니다."; }
            };
        }

        private static SolidColorBrush Brush(string color) { return (SolidColorBrush)new BrushConverter().ConvertFromString(color); }

        private async Task Start()
        {
            if (installed != null)
            {
                try { Process.Start(new ProcessStartInfo(installed) { WorkingDirectory = Path.GetDirectoryName(installed), UseShellExecute = true }); Close(); }
                catch (Exception ex) { MessageBox.Show(this, ex.Message, "실행하지 못했습니다."); }
                return;
            }
            cancellation = new CancellationTokenSource();
            busy = true; action.IsEnabled = false; cancel.Content = "중단";
            var engine = new Engine(options, value => Dispatcher.BeginInvoke(new Action(delegate { status.Text = value.Text; bar.Value = Math.Max(0, Math.Min(1, value.Fraction)); })), cancellation.Token);
            try
            {
                installed = await Task.Run(() => engine.Install());
                if (installed == null) detail.Text = "이미 최신 버전입니다.\n지금 쓰는 예향Studio를 그대로 쓰시면 됩니다.";
                else
                {
                    detail.Text = "설치를 마쳤습니다.\n기존에 받은 AI 모델은 다음 업데이트에도 사용합니다.";
                    action.Content = "예향Studio 열기";
                }
            }
            catch (OperationCanceledException) { engine.Log("CANCELLED"); status.Text = "설치를 중단했습니다. 기존 편집기는 그대로 두었습니다."; }
            catch (Exception ex) { engine.Log("FAIL " + ex); status.Text = "설치를 마치지 못했습니다.\n" + ex.Message; action.Content = "다시 시도"; }
            finally { busy = false; action.IsEnabled = true; cancel.Content = "닫기"; cancellation.Dispose(); if (closeRequested) Close(); }
        }
    }

    internal static class Entry
    {
        [STAThread]
        public static int Main(string[] args)
        {
            Options options = null;
            try
            {
                options = Options.Parse(args);
                if (!Environment.Is64BitOperatingSystem) throw new PlatformNotSupportedException("Windows 64비트 PC에서 설치해 주세요.");
                if (options.Quiet)
                {
                    var engine = new Engine(options, null, CancellationToken.None);
                    try { engine.Install(); return 0; }
                    catch (Exception ex) { engine.Log("FAIL " + ex); return 1; }
                }
                new Application().Run(new SetupWindow(options));
                return 0;
            }
            catch (Exception ex)
            {
                if (options == null || !options.Quiet) MessageBox.Show(ex.Message, "예향Studio 설치", MessageBoxButton.OK, MessageBoxImage.Error);
                return 1;
            }
        }
    }
}
