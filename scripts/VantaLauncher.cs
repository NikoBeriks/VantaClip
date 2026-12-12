using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("VANTA Clips")]
[assembly: AssemblyDescription("VANTA Clips 1.4.0-rc.1 — Obsidian AI Studio, ClipMaster & Native MCP")]
[assembly: AssemblyCompany("VANTA Personal Studio")]
[assembly: AssemblyProduct("VANTA Clips")]
[assembly: AssemblyVersion("1.4.0.0")]
[assembly: AssemblyFileVersion("1.4.0.0")]
[assembly: AssemblyInformationalVersion("1.4.0-rc.1")]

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
                    File.AppendAllText(logPath, ">>> " + exe + " " + args + "\r\n" + stdout + "\r\n" + stderr + "\r\n");
                    return p.ExitCode == 0;
                }
            }
            catch (Exception ex)
            {
                try { File.AppendAllText(logPath, "EXCEPTION: " + ex + "\r\n"); } catch { }
                return false;
            }
        }

        static bool CheckDependencies(string pyConsole)
        {
            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = pyConsole,
                    Arguments = "-E -c \"from importlib.util import find_spec; import importlib.metadata as m; import sys; names='fastapi uvicorn httpx PIL python_multipart jsonschema mcp_types mcp av faster_whisper cv2'.split(); sys.exit(0 if all(find_spec(n) for n in names) and m.version('mcp') == '2.3.0' else 1)\"",
                    UseShellExecute = false,
                    CreateNoWindow = true
                };
                using (var p = Process.Start(psi))
                {
                    if (p == null) return false;
                    p.WaitForExit(15000);
                    return p.HasExited && p.ExitCode == 0;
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
            if (!File.Exists(vantaPy))
            {
                MessageBox.Show("Не найден файл vanta.py рядом с VANTA-Clips.exe.", "VANTA Clips 1.4.0-rc.1", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }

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
                    dataDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "VANTA Clips", "data");
                }
            }
            Directory.CreateDirectory(dataDir);

            string extraArgs = string.Join(" ", args);
            bool headless = extraArgs.IndexOf("--headless", StringComparison.OrdinalIgnoreCase) >= 0;

            Form splash = null;
            Label lblSub = null;
            if (!headless)
            {
                splash = new Form
                {
                    FormBorderStyle = FormBorderStyle.None,
                    StartPosition = FormStartPosition.CenterScreen,
                    Size = new Size(440, 175),
                    BackColor = Color.FromArgb(10, 12, 18),
                    TopMost = true
                };
                var lblTitle = new Label
                {
                    Text = "VANTA CLIPS",
                    ForeColor = Color.FromArgb(238, 242, 249),
                    Font = new Font("Segoe UI", 18, FontStyle.Bold),
                    AutoSize = false,
                    TextAlign = ContentAlignment.MiddleCenter,
                    Dock = DockStyle.Top,
                    Height = 76
                };
                lblSub = new Label
                {
                    Text = "1.4.0-rc.1 · Запуск Obsidian AI Studio...",
                    ForeColor = Color.FromArgb(148, 163, 184),
                    Font = new Font("Segoe UI", 10),
                    AutoSize = false,
                    TextAlign = ContentAlignment.TopCenter,
                    Dock = DockStyle.Fill
                };
                splash.Controls.Add(lblSub);
                splash.Controls.Add(lblTitle);
                splash.Show();
                Application.DoEvents();
            }

            string pyConsole;
            string pyExe = FindPythonPair(appDir, out pyConsole);
            string reqPath = Path.Combine(appDir, "requirements.txt");

            if (string.IsNullOrEmpty(pyConsole) || !CheckDependencies(pyConsole))
            {
                if (lblSub != null)
                {
                    lblSub.Text = "1.4.0-rc.1 · Подготовка изолированного окружения (.venv)...";
                    Application.DoEvents();
                }
                string depLog = Path.Combine(dataDir, "logs", "setup_deps.log");
                if (!EnsureIsolatedVenv(appDir, reqPath, depLog, out pyExe, out pyConsole))
                {
                    if (splash != null) { splash.Close(); splash.Dispose(); }
                    MessageBox.Show(
                        "Не удалось подготовить изолированное Python-окружение VANTA Clips 1.4.0-rc.1.\nУбедитесь, что установлен Python 3.11+ и проверьте лог: " + depLog,
                        "VANTA Clips 1.4.0-rc.1",
                        MessageBoxButtons.OK,
                        MessageBoxIcon.Error
                    );
                    return 1;
                }
                if (lblSub != null)
                {
                    lblSub.Text = "1.4.0-rc.1 · Окружение готово · Запуск студии...";
                    Application.DoEvents();
                }
            }

            try
            {
                var psi = new ProcessStartInfo
                {
                    FileName = headless ? pyConsole : pyExe,
                    Arguments = "-E \"" + vantaPy + "\"" + (string.IsNullOrWhiteSpace(extraArgs) ? "" : " " + extraArgs),
                    WorkingDirectory = appDir,
                    UseShellExecute = false,
                    CreateNoWindow = true
                };
                psi.EnvironmentVariables["VANTA_DATA_DIR"] = dataDir;
                psi.EnvironmentVariables["PYTHONUTF8"] = "1";

                var proc = Process.Start(psi);
                if (splash != null)
                {
                    for (int tick = 0; tick < 25; tick++)
                    {
                        Thread.Sleep(120);
                        Application.DoEvents();
                        if (proc != null && proc.HasExited)
                        {
                            splash.Close();
                            splash.Dispose();
                            string logFile = Path.Combine(dataDir, "logs", "desktop_runtime.log");
                            string errTail = File.Exists(logFile) ? File.ReadAllText(logFile) : "Нет журнала запуска.";
                            if (errTail.Length > 700) errTail = errTail.Substring(errTail.Length - 700);
                            MessageBox.Show("VANTA Clips 1.4.0-rc.1 завершился при запуске:\n\n" + errTail, "VANTA Clips 1.4.0-rc.1", MessageBoxButtons.OK, MessageBoxIcon.Error);
                            return proc.ExitCode != 0 ? proc.ExitCode : 1;
                        }
                    }
                    splash.Close();
                    splash.Dispose();
                }
                if (headless && proc != null)
                {
                    proc.WaitForExit();
                    return proc.ExitCode;
                }
                return 0;
            }
            catch (Exception ex)
            {
                if (splash != null) { splash.Close(); splash.Dispose(); }
                MessageBox.Show("Ошибка запуска VANTA Clips 1.4.0-rc.1:\n" + ex.Message, "VANTA Clips 1.4.0-rc.1", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
        }
    }
}
