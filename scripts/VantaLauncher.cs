using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("VANTA Clips")]
[assembly: AssemblyDescription("VANTA Clips 2.0.0-test.1 — Obsidian AI Studio, ClipMaster & Native MCP")]
[assembly: AssemblyCompany("VANTA Personal Studio")]
[assembly: AssemblyProduct("VANTA Clips")]
[assembly: AssemblyVersion("2.0.0.1")]
[assembly: AssemblyFileVersion("2.0.0.1")]
[assembly: AssemblyInformationalVersion("2.0.0-test.1")]

namespace VantaClipsLauncher
{
    static class Program
    {
        static string FindSystemPython()
        {
            string localApp = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
            string[] dirs = new string[]
            {
                Path.Combine(localApp, @"Programs\Python\Python314"),
                Path.Combine(localApp, @"Programs\Python\Python313"),
                Path.Combine(localApp, @"Programs\Python\Python312"),
                Path.Combine(localApp, @"Programs\Python\Python311"),
            };
            foreach (var d in dirs)
            {
                string py = Path.Combine(d, "python.exe");
                if (File.Exists(py)) return py;
            }
            string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
            foreach (var rawDir in pathEnv.Split(';'))
            {
                try
                {
                    string dir = (rawDir ?? "").Trim();
                    if (string.IsNullOrWhiteSpace(dir) || dir.IndexOf("WindowsApps", StringComparison.OrdinalIgnoreCase) >= 0) continue;
                    string py = Path.Combine(dir, "python.exe");
                    if (File.Exists(py)) return py;
                }
                catch { }
            }
            return null;
        }

        static string FindPythonPair(string appDir, out string pythonConsoleExe)
        {
            string[] dirs = new string[]
            {
                Path.Combine(appDir, ".venv", "Scripts"),
                Path.Combine(appDir, "python"),
            };
            foreach (var d in dirs)
            {
                string pw = Path.Combine(d, "pythonw.exe");
                string py = Path.Combine(d, "python.exe");
                if (File.Exists(pw) && File.Exists(py)) { pythonConsoleExe = py; return pw; }
                if (File.Exists(py)) { pythonConsoleExe = py; return py; }
            }
            pythonConsoleExe = null;
            return null;
        }

        static bool RunCmd(string exe, string args, string logPath)
        {
            try
            {
                Directory.CreateDirectory(Path.GetDirectoryName(logPath));
                var psi = new ProcessStartInfo
                {
                    FileName = exe,
                    Arguments = args,
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true
                };
                using (var p = Process.Start(psi))
                {
                    if (p == null) return false;
                    string stderr = "";
                    var errThread = new Thread(() => { try { stderr = p.StandardError.ReadToEnd(); } catch { } });
                    errThread.IsBackground = true;
                    errThread.Start();
                    string stdout = p.StandardOutput.ReadToEnd();
                    errThread.Join(15000);
                    p.WaitForExit();
                    File.AppendAllText(logPath, DateTime.Now.ToString("s") + " Python exit=" + p.ExitCode + Environment.NewLine);
                    return p.ExitCode == 0;
                }
            }
            catch (Exception ex)
            {
                try { File.AppendAllText(logPath, "Python: " + ex.GetType().Name + Environment.NewLine); } catch { }
                return false;
            }
        }

        static string missing = "";
        static bool CheckDependencies(string pyConsole)
        {
            missing = "";
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = pyConsole,
                    Arguments = RuntimeFiles.Check(AppDomain.CurrentDomain.BaseDirectory),
                    UseShellExecute = false,
                    CreateNoWindow = true
                };
                using (var p = Process.Start(psi))
                {
                    if (p == null) return false;
                    if (!p.WaitForExit(30000)) { p.Kill(); return false; }
                    if (p.ExitCode >= 100 && p.ExitCode < 200)
                    {
                        // Only read names from the manifest-verified requirements file.
                        int index = p.ExitCode - 100;
                        foreach (string line in File.ReadAllLines(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "requirements.txt")))
                            if (line.Trim() != "" && !line.StartsWith("#") && index-- == 0)
                                missing = "Проверьте пакет " + line + ". ";
                    }
                    return p.ExitCode == 0;
                }
            }
            catch { return false; }
        }

        static bool EnsureIsolatedVenv(string appDir, string reqPath, string logPath, out string pyExe, out string pyConsole)
        {
            pyExe = FindPythonPair(appDir, out pyConsole);
            if (!string.IsNullOrEmpty(pyConsole) && CheckDependencies(pyConsole))
            {
                return true;
            }

            string venvDir = Path.Combine(appDir, ".venv");
            string venvPy = Path.Combine(venvDir, "Scripts", "python.exe");
            if (!File.Exists(venvPy))
            {
                string sysPy = FindSystemPython();
                if (string.IsNullOrEmpty(sysPy)) return false;
                if (!RunCmd(sysPy, "-m venv \"" + venvDir + "\"", logPath)) return false;
            }
            if (!File.Exists(venvPy)) return false;

            if (File.Exists(reqPath))
            {
                if (!RunCmd(venvPy, "-E -m pip install --disable-pip-version-check --progress-bar off -r \"" + reqPath + "\"", logPath))
                {
                    return false;
                }
            }
            pyExe = FindPythonPair(appDir, out pyConsole);
            return !string.IsNullOrEmpty(pyConsole) && CheckDependencies(pyConsole);
        }

        [STAThread]
        static int Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);

            string appDir = AppDomain.CurrentDomain.BaseDirectory;
            string vantaPy = Path.Combine(appDir, "vanta.py");
            // Determine data dir: portable if portable.flag or local vanta_data exists, else %LOCALAPPDATA%\VANTA Clips\data
            string dataDir = Environment.GetEnvironmentVariable("VANTA_DATA_DIR");
            if (string.IsNullOrWhiteSpace(dataDir))
            {
                if (File.Exists(Path.Combine(appDir, "portable.flag")) || Directory.Exists(Path.Combine(appDir, "vanta_data")))
                {
                    dataDir = Path.Combine(appDir, "vanta_data");
                }
                else
                {
                    dataDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "VANTA Clips 2 TEST", "data");
                }
            }
            Directory.CreateDirectory(dataDir);

            string extraArgs = string.Join(" ", args);
            bool headless = extraArgs.IndexOf("--headless", StringComparison.OrdinalIgnoreCase) >= 0;

            string logs = Path.Combine(dataDir, "logs");
            Directory.CreateDirectory(logs);
            string log = Path.Combine(logs, "native.log");
            bool repair = false;
            while (true)
            {
                Form splash = null;
                int code = 35;
                string stage = "Проверка обновления";
                try
                {
                    if (!headless)
                    {
                        splash = new Form { FormBorderStyle = FormBorderStyle.None,
                            StartPosition = FormStartPosition.CenterScreen, Size = new Size(460, 150),
                            BackColor = Color.FromArgb(10, 12, 18) };
                        splash.Controls.Add(new Label { Text = "VANTA CLIPS\r\n" + RuntimeFiles.Version +
                            (repair ? " · Восстановление…" : " · Запуск Obsidian AI Studio…"),
                            ForeColor = Color.White, Font = new Font("Segoe UI", 13),
                            Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter });
                        splash.Show();
                        Application.DoEvents();
                    }
                    if (Directory.Exists(Path.Combine(appDir, ".updating")) &&
                        !(repair && File.Exists(Path.Combine(appDir, ".updating", "launcher-repair"))))
                        throw new IOException();
                    if (repair || (!Directory.Exists(Path.Combine(appDir, ".venv")) &&
                                   !Directory.Exists(Path.Combine(appDir, "python"))))
                    {
                        stage = "Восстановление файлов и Python";
                        code = 38;
                        RuntimeFiles.Update(appDir, dataDir, false, () => {
                            string console;
                            FindPythonPair(appDir, out console);
                            return console != null && CheckDependencies(console);
                        }, () => {
                            code = 31;
                            string exe, console;
                            if (!EnsureIsolatedVenv(appDir, Path.Combine(appDir, "requirements.txt"),
                                Path.Combine(logs, "setup_deps.log"), out exe, out console))
                                throw new IOException();
                        });
                    }
                    stage = "Проверка файлов";
                    code = 36;
                    using (var lease = File.Open(Path.Combine(appDir, ".runtime-use"), FileMode.OpenOrCreate,
                                                 FileAccess.ReadWrite, FileShare.ReadWrite))
                    {
                        RuntimeFiles.Verify(appDir);
                        stage = "Проверка Python";
                        code = 31;
                        string pyConsole;
                        string pyExe = FindPythonPair(appDir, out pyConsole);
                        if (pyConsole == null || !CheckDependencies(pyConsole)) throw new IOException();
                        stage = "Подключение к локальному серверу";
                        code = 34;
                        var psi = new ProcessStartInfo {
                            FileName = headless ? pyConsole : pyExe,
                            Arguments = "-E -X utf8 \"" + vantaPy + "\" " + extraArgs,
                            WorkingDirectory = appDir, UseShellExecute = false, CreateNoWindow = true
                        };
                        psi.EnvironmentVariables["VANTA_DATA_DIR"] = dataDir;
                        psi.EnvironmentVariables.Remove("VANTA_MCP_CLIENT_TOKEN");
                        using (var proc = Process.Start(psi))
                        {
                            if (splash != null)
                            {
                                for (int tick = 0; tick < 25 && !proc.WaitForExit(120); tick++)
                                    Application.DoEvents();
                                splash.Dispose();
                                splash = null;
                            }
                            proc.WaitForExit();
                            code = proc.ExitCode;
                            if (code == 0 || headless) return code;
                        }
                    }
                }
                catch (Exception) { }
                finally { if (splash != null) splash.Dispose(); }
                string report = RuntimeFiles.Version + " · " + stage + " · " + code + Environment.NewLine + Reason(code);
                try { File.AppendAllText(log, DateTime.Now.ToString("s") + " Launcher " + code + Environment.NewLine); }
                catch (IOException) { }
                if (headless) return code;
                var choice = Recovery(report, log);
                if (choice != DialogResult.Retry && choice != DialogResult.Yes) return code;
                repair = choice == DialogResult.Yes;
            }
        }

        static string Reason(int code)
        {
            switch (code)
            {
                case 23: case 37: return "Профиль занят или работает другая версия. Завершите задачи и закройте VANTA MCP и старые окна.";
                case 31: return missing + "Проверьте Python 3.11+, зависимости requirements.txt и MCP 2.3.0. Для восстановления окружения может понадобиться интернет.";
                case 32: return "Ошибка SQLite. Сохраните копию библиотеки. Восстановление запуска не изменяет базу.";
                case 33: return "Локальный порт недоступен. Освободите его или запустите без --port.";
                case 35: return "Установка не завершена или файлы недоступны. Повторите Setup.";
                case 36: return "Файлы отсутствуют или отличаются от сборки. Выберите восстановление.";
                case 38: return "Восстановление прервано. Закройте VANTA Clips и VANTA MCP, проверьте доступ к папке и повторите Setup.";
                default: return "Сервер или окно не подтвердили готовность. Откройте журнал для уточнения этапа.";
            }
        }

        static DialogResult Recovery(string report, string log)
        {
            using (var form = new Form { Text = "VANTA Clips · Восстановление запуска",
                StartPosition = FormStartPosition.CenterScreen, ClientSize = new Size(620, 250),
                Font = new Font("Segoe UI", 10), AutoScaleMode = AutoScaleMode.Dpi })
            {
                form.Controls.Add(new Label { Text = report, Left = 20, Top = 18, Width = 580, Height = 100 });
                var retry = new Button { Text = "Повторить подключение", DialogResult = DialogResult.Retry };
                var repair = new Button { Text = "Восстановить запуск", DialogResult = DialogResult.Yes };
                var open = new Button { Text = "Открыть журнал" };
                var copy = new Button { Text = "Копировать диагностику" };
                open.Click += (sender, e) => {
                    try { Process.Start("notepad.exe", "\"" + log + "\""); }
                    catch { MessageBox.Show("Не удалось открыть журнал."); }
                };
                copy.Click += (sender, e) => {
                    try { Clipboard.SetText(report); copy.Text = "Скопировано"; }
                    catch { MessageBox.Show("Буфер обмена недоступен."); }
                };
                int n = 0;
                foreach (var b in new[] { retry, repair, open, copy })
                {
                    b.SetBounds(20 + 295 * (n % 2), 125 + 50 * (n / 2), 280, 42);
                    form.Controls.Add(b);
                    n++;
                }
                form.AcceptButton = retry;
                return form.ShowDialog();
            }
        }
    }
}
