using System;
using System.IO;
using System.IO.Compression;
using System.Management;
using System.Reflection;
using System.Security.Cryptography;

internal static class RuntimeFiles
{
    internal const string Version = "1.4.0-rc.3-dev";
    internal static string Check(string root)
    {
        return "-I \"" + Path.Combine(root, "runtime_guard.py") + "\" --check";
    }
    static readonly string[] Items = { "vanta_backend", "frontend", "bin", "requirements.txt",
        "vanta.py", "vanta_mcp.py", "runtime_guard.py", "vanta_icon.ico", "runtime.sha256",
        ".venv", "VANTA-Clips.exe" };

    static string Hash(Stream input)
    {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(input)).Replace("-", "");
    }

    internal static void Verify(string root)
    {
        string manifest = Path.Combine(root, "runtime.sha256");
        using (var expected = Assembly.GetExecutingAssembly().GetManifestResourceStream("manifest"))
        using (var actual = File.OpenRead(manifest))
            if (Hash(expected) != Hash(actual)) throw new InvalidDataException();
        var rows = File.ReadAllLines(manifest);
        if (rows[0] != Version) throw new InvalidDataException();
        for (int i = 1; i < rows.Length; i++)
            using (var file = File.OpenRead(Path.Combine(root, rows[i].Substring(66))))
                if (Hash(file) != rows[i].Substring(0, 64)) throw new InvalidDataException();
    }

    static void Move(string from, string to)
    {
        if (Directory.Exists(from)) Directory.Move(from, to);
        else if (File.Exists(from)) File.Move(from, to);
    }

    // One directory per attempt. A crash during rollback is itself recoverable.
    static void Restore(string root, string tx)
    {
        foreach (string item in Items)
        {
            string target = Path.Combine(root, item);
            string old = Path.Combine(tx, "old", item);
            string absent = Path.Combine(tx, "absent-" + item);
            if (!Directory.Exists(old) && !File.Exists(old) && !File.Exists(absent)) continue;
            Move(target, Path.Combine(tx, "failed-" + Guid.NewGuid().ToString("N")));
            Move(old, target);
        }
        Archive(root, tx);
    }

    static void Archive(string root, string tx)
    {
        Directory.Move(tx, Path.Combine(root, ".rollback-" + Guid.NewGuid().ToString("N")));
    }

    internal static void Update(string root, string data, bool setup, Func<bool> healthy, Action provision)
    {
        Directory.CreateDirectory(data);
        using (var exclusive = File.Open(Path.Combine(root, ".runtime-use"), FileMode.OpenOrCreate,
                                         FileAccess.ReadWrite, FileShare.None))
        using (var broker = File.Open(Path.Combine(data, "runtime.lock"), FileMode.OpenOrCreate,
                                      FileAccess.ReadWrite, FileShare.ReadWrite))
        {
            broker.Lock(0, 1);
            // RC.1/2 stdio clients predate .runtime-use and can relaunch a worker.
            using (var query = new ManagementObjectSearcher(
                "SELECT CommandLine FROM Win32_Process WHERE Name='python.exe' OR Name='pythonw.exe'"))
            using (var processes = query.Get())
                foreach (ManagementObject p in processes)
                {
                    string cmd = (string)p["CommandLine"] ?? "";
                    if (cmd.IndexOf(Path.Combine(root, "vanta_mcp.py"), StringComparison.OrdinalIgnoreCase) >= 0 ||
                        cmd.IndexOf(Path.Combine(root, "vanta.py"), StringComparison.OrdinalIgnoreCase) >= 0)
                        throw new IOException("Закройте VANTA Clips и подключения VANTA MCP, затем повторите.");
                }
            string tx = Path.Combine(root, ".updating");
            if (setup && !Directory.Exists(tx) && !File.Exists(Path.Combine(root, "VANTA-Clips.exe"))
                && !File.Exists(Path.Combine(root, "runtime.sha256")))
                foreach (string item in Items)
                    if (Directory.Exists(Path.Combine(root, item)) || File.Exists(Path.Combine(root, item)))
                        throw new IOException("Выберите отдельный каталог для VANTA Clips.");
            if (Directory.Exists(tx))
            {
                if (!setup && !File.Exists(Path.Combine(tx, "launcher-repair")))
                    throw new IOException("Повторите Setup.");
                Restore(root, tx);
            }
            string stage = Path.Combine(tx, "new");
            Directory.CreateDirectory(stage);
            if (!setup) File.WriteAllText(Path.Combine(tx, "launcher-repair"), Version);
            Directory.CreateDirectory(Path.Combine(tx, "old"));
            try
            {
                using (var input = Assembly.GetExecutingAssembly().GetManifestResourceStream("payload"))
                using (var digest = new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("digest")))
                {
                    if (Hash(input) != digest.ReadToEnd().Trim()) throw new InvalidDataException();
                    input.Position = 0;
                    using (var archive = new ZipArchive(input, ZipArchiveMode.Read))
                        foreach (var entry in archive.Entries)
                        {
                            if (entry.Name == "" || entry.FullName == "portable.flag") continue;
                            string dest = Path.GetFullPath(Path.Combine(stage, entry.FullName));
                            if (!dest.StartsWith(stage + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                                throw new InvalidDataException();
                            Directory.CreateDirectory(Path.GetDirectoryName(dest));
                            entry.ExtractToFile(dest);
                        }
                }
                Verify(stage);
                const string worker = @"bin\vanta-stream-worker.exe";
                if (File.Exists(Path.Combine(root, worker)) && !File.Exists(Path.Combine(stage, worker)))
                    throw new InvalidDataException("Выберите комплект с Rust Stream Worker.");
                bool onlyEnvironment = false;
                if (!setup)
                {
                    try { Verify(root); onlyEnvironment = true; }
                    catch (InvalidDataException) { }
                    catch (IOException) { }
                }
                foreach (string item in Items)
                {
                    if (onlyEnvironment && item != ".venv") continue;
                    if (item == "VANTA-Clips.exe" && !setup) continue;
                    if (item == ".venv" && healthy()) continue;
                    string target = Path.Combine(root, item);
                    if (Directory.Exists(target) || File.Exists(target))
                        Move(target, Path.Combine(tx, "old", item));
                    else File.WriteAllText(Path.Combine(tx, "absent-" + item), "");
                    if (item == ".venv") provision();
                    else Move(Path.Combine(stage, item), target);
                }
                Verify(root);
                if (!healthy()) throw new InvalidDataException("Проверьте Python и зависимости.");
                Archive(root, tx);
            }
            catch
            {
                Restore(root, tx);
                throw;
            }
        }
    }
}
