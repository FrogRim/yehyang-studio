using System;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Web.Script.Serialization;
using Data = System.Collections.Generic.Dictionary<string, object>;

namespace YehyangStudio
{
    internal static class Updates
    {
        private static string Folder
        {
            get { return AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar); }
        }

        internal static string InstalledRoot(string folder)
        {
            var versions = Directory.GetParent(folder.TrimEnd(Path.DirectorySeparatorChar));
            return versions != null && versions.Name.Equals("versions", StringComparison.OrdinalIgnoreCase) && versions.Parent != null
                ? versions.Parent.FullName : null;
        }

        internal static string InstalledVersion()
        {
            return InstalledRoot(Folder) == null ? null : Path.GetFileName(Folder);
        }

        internal static bool Newer(string candidate, string baseline)
        {
            Version incoming, current;
            return Version.TryParse(candidate.Split('-')[0], out incoming) && Version.TryParse(baseline.Split('-')[0], out current)
                && incoming > current;
        }

        internal static string NewerEntry(string root, string running)
        {
            try
            {
                var current = new JavaScriptSerializer().DeserializeObject(File.ReadAllText(Path.Combine(root, "current.json"), Encoding.UTF8)) as Data;
                string version = Values.Str(current, "version"), entry = Values.Str(current, "entry");
                if (!Newer(version, running) || entry.Length == 0) return null;
                string path = Path.Combine(root, "versions", version, entry);
                return File.Exists(path) ? path : null;
            }
            catch (IOException) { return null; }
            catch (UnauthorizedAccessException) { return null; }
            catch (ArgumentException) { return null; }
            catch (InvalidOperationException) { return null; }
            catch (NotSupportedException) { return null; }
        }

        internal static bool OpenNewerVersion()
        {
            string root = InstalledRoot(Folder);
            string newer = root == null ? null : NewerEntry(root, Path.GetFileName(Folder));
            if (newer == null) return false;
            try
            {
                Process.Start(new ProcessStartInfo(newer) { WorkingDirectory = Path.GetDirectoryName(newer), UseShellExecute = false }).Dispose();
                return true;
            }
            catch (Win32Exception) { return false; }
        }

        internal static string CheckInBackground()
        {
            string root = InstalledRoot(Folder), setup = Path.Combine(Folder, "YehyangStudio-Setup.exe");
            if (root == null || !File.Exists(setup)) return null;
            var start = new ProcessStartInfo(setup, "--update --quiet --root \"" + root + "\"")
            {
                UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = root
            };
            try { Process.Start(start).Dispose(); return null; }
            catch (Win32Exception ex) { return ex.Message; }
        }

        internal static bool FirstRunAfterUpdate(string settings, string running)
        {
            string record = Path.Combine(settings, "last-version.txt");
            try
            {
                string seen = File.Exists(record) ? File.ReadAllText(record, Encoding.UTF8).Trim() : null;
                if (seen != null && !Newer(running, seen)) return false;
                Directory.CreateDirectory(settings);
                File.WriteAllText(record, running, new UTF8Encoding(false));
                return seen != null;
            }
            catch (IOException) { return false; }
            catch (UnauthorizedAccessException) { return false; }
        }
    }
}
