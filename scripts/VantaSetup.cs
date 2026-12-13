using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("VANTA Clips Setup")]
[assembly: AssemblyDescription("Установщик VANTA Clips 2.0.0-test.1")]
[assembly: AssemblyCompany("VANTA Personal Studio")]
[assembly: AssemblyProduct("VANTA Clips 2.0.0-test.1")]
[assembly: AssemblyVersion("2.0.0.1")]
[assembly: AssemblyFileVersion("2.0.0.1")]
[assembly: AssemblyInformationalVersion("2.0.0-test.1")]

namespace VantaClipsSetup
{
    public class SetupForm : Form
    {
        private TextBox txtDir;
        private CheckBox chkDesktop;
        private CheckBox chkStartMenu;
        private CheckBox chkLaunch;
        private ProgressBar progress;
        private Label lblStatus;
        private Button btnInstall;

        public SetupForm()
        {
            Text = "Установка VANTA Clips 2.0.0-test.1";
            Size = new Size(540, 390);
            StartPosition = FormStartPosition.CenterScreen;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            BackColor = Color.FromArgb(10, 12, 18);
            ForeColor = Color.FromArgb(238, 242, 249);
            Font = new Font("Segoe UI", 9.5f);

            var lblTitle = new Label
            {
                Text = "VANTA CLIPS 2.0.0-test.1",
                Font = new Font("Segoe UI", 16, FontStyle.Bold),
                ForeColor = Color.White,
                Location = new Point(24, 20),
                AutoSize = true
            };
            var lblSub = new Label
            {
                Text = "Персональный ИИ-монтажёр и Native MCP для Twitch, TikTok, Shorts и Reels.\nВаши данные сохраняются; создаётся изолированное Python-окружение (.venv).",
                ForeColor = Color.FromArgb(156, 168, 188),
                Location = new Point(24, 56),
                Size = new Size(480, 42)
            };

            var lblDir = new Label { Text = "Папка установки:", Location = new Point(24, 112), AutoSize = true };
            txtDir = new TextBox
            {
                Text = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "VANTA Clips 2 TEST"),
                Location = new Point(24, 136),
                Size = new Size(400, 26),
                BackColor = Color.FromArgb(20, 24, 34),
                ForeColor = Color.White,
                BorderStyle = BorderStyle.FixedSingle
            };
            var btnBrowse = new Button
            {
                Text = "Обзор...",
                Location = new Point(432, 135),
                Size = new Size(76, 26),
                FlatStyle = FlatStyle.Flat,
                BackColor = Color.FromArgb(30, 36, 48),
                ForeColor = Color.White
            };
            txtDir.ReadOnly = true;
            btnBrowse.Enabled = false;
            btnBrowse.Click += (s, e) =>
            {
                using (var dlg = new FolderBrowserDialog { SelectedPath = txtDir.Text })
                {
                    if (dlg.ShowDialog() == DialogResult.OK) txtDir.Text = dlg.SelectedPath;
                }
            };

            chkDesktop = new CheckBox { Text = "Создать ярлык на рабочем столе", Checked = true, Location = new Point(24, 178), AutoSize = true };
            chkStartMenu = new CheckBox { Text = "Создать ярлык в меню Пуск", Checked = true, Location = new Point(24, 204), AutoSize = true };
            chkLaunch = new CheckBox { Text = "Запустить VANTA Clips после установки", Checked = true, Location = new Point(24, 230), AutoSize = true };

            progress = new ProgressBar { Location = new Point(24, 268), Size = new Size(484, 18), Style = ProgressBarStyle.Continuous };
            lblStatus = new Label { Text = "Готово к установке.", ForeColor = Color.FromArgb(180, 192, 210), Location = new Point(24, 292), Size = new Size(484, 22) };

            btnInstall = new Button
            {
                Text = "Установить",
                Location = new Point(372, 316),
                Size = new Size(136, 32),
                FlatStyle = FlatStyle.Flat,
                BackColor = Color.FromArgb(229, 234, 242),
                ForeColor = Color.FromArgb(10, 12, 18),
                Font = new Font("Segoe UI", 9.5f, FontStyle.Bold)
            };
            btnInstall.Click += async (s, e) => await RunInstallAsync(false);

            Controls.AddRange(new Control[] { lblTitle, lblSub, lblDir, txtDir, btnBrowse, chkDesktop, chkStartMenu, chkLaunch, progress, lblStatus, btnInstall });
        }

        public static void CreateShortcut(string lnkPath, string targetPath, string workDir, string iconPath)
        {
            Type t = Type.GetTypeFromProgID("WScript.Shell");
            dynamic shell = Activator.CreateInstance(t);
            dynamic sc = shell.CreateShortcut(lnkPath);
            sc.TargetPath = targetPath;
            sc.WorkingDirectory = workDir;
            sc.Description = "VANTA Clips 2.0.0-test.1 — AI Auto-Clipper, ClipMaster & Native MCP";
            if (File.Exists(iconPath)) sc.IconLocation = iconPath;
            sc.Save();
        }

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

        static bool RunProcess(string exe, string args, string logPath)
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
                var errTask = Task.Run(() => p.StandardError.ReadToEnd());
                string stdout = p.StandardOutput.ReadToEnd();
                string stderr = errTask.GetAwaiter().GetResult();
                p.WaitForExit();
                File.AppendAllText(logPath, DateTime.Now.ToString("s") + " Python exit=" + p.ExitCode + Environment.NewLine);
                return p.ExitCode == 0;
            }
        }

        static void SetupIsolatedVenv(string installDir, Action<int, string> onProgress)
        {
            string venvDir = Path.Combine(installDir, ".venv");
            string venvPy = Path.Combine(venvDir, "Scripts", "python.exe");
            string reqPath = Path.Combine(installDir, "requirements.txt");
            string logPath = Path.Combine(installDir, "data", "logs", "installer_venv.log");

            if (!File.Exists(venvPy))
            {
                string sysPy = FindSystemPython();
                if (string.IsNullOrEmpty(sysPy))
                {
                    throw new Exception("Не найден Python 3.11+ на этом ПК. Установите Python с python.org и повторите установку.");
                }
                onProgress(68, "Создание изолированного окружения (.venv)...");
                if (!RunProcess(sysPy, "-m venv \"" + venvDir + "\"", logPath))
                {
                    throw new Exception("Не удалось создать .venv. См. лог: " + logPath);
                }
            }

            onProgress(74, "Установка зависимостей (включая MCP SDK 2.3.0) в .venv...");
            if (File.Exists(reqPath))
            {
                if (!RunProcess(venvPy, "-E -m pip install --disable-pip-version-check --progress-bar off -r \"" + reqPath + "\"", logPath))
                {
                    throw new Exception("Не удалось установить зависимости в .venv. См. лог: " + logPath);
                }
            }

            if (!RunProcess(venvPy, "-E -c \"import importlib.metadata as m, fastapi, uvicorn, jsonschema, mcp_types; from mcp.server import Server; assert m.version('mcp') == '2.3.0'\"", logPath))
            {
                throw new Exception("Проверка изолированного окружения (.venv, mcp==2.3.0, jsonschema) не пройдена. См. лог: " + logPath);
            }
        }

        public static void PerformInstall(string installDir, bool desktopShortcut, bool startMenuShortcut, bool registerUninstall, Action<int, string> onProgress)
        {
            onProgress(8, "Подготовка каталога установки...");
            var testDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "VANTA Clips 2 TEST");
            if (!String.Equals(Path.GetFullPath(installDir).TrimEnd(Path.DirectorySeparatorChar), testDir, StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("Сборку TEST можно установить только в отдельную папку " + testDir);
            foreach (var dir in new[] { testDir, Path.Combine(testDir, "data") })
                if (Directory.Exists(dir) && (File.GetAttributes(dir) & FileAttributes.ReparsePoint) != 0)
                    throw new InvalidOperationException("Для TEST нужна отдельная папка без перенаправления.");
            Directory.CreateDirectory(installDir);

            installDir = Path.GetFullPath(installDir);
            string data = Path.Combine(installDir, "data");
            Directory.CreateDirectory(Path.Combine(data, "logs"));
            string python = Path.Combine(installDir, @".venv\Scripts\python.exe");
            try
            {
                onProgress(18, "Проверка процессов, файлов и окружения...");
                RuntimeFiles.Update(installDir, data, true, () =>
                {
                    if (!File.Exists(python)) return false;
                    try
                    {
                        return RunProcess(python, RuntimeFiles.Check(installDir),
                            Path.Combine(data, "logs", "installer_venv.log"));
                    }
                    catch { return false; }
                }, () => SetupIsolatedVenv(installDir, onProgress));

                string exePath = Path.Combine(installDir, "VANTA-Clips.exe");
                string icoPath = Path.Combine(installDir, "vanta_icon.ico");
                string uninstallBat = Path.Combine(installDir, "Uninstall-VANTA-Clips.cmd");
                string deskLnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "VANTA Clips 2 TEST.lnk");
                string smLnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "VANTA Clips 2 TEST.lnk");

                onProgress(86, "Создание ярлыков Windows...");
                if (desktopShortcut)
                {
                    CreateShortcut(deskLnk, exePath, installDir, icoPath);
                }
                if (startMenuShortcut)
                {
                    CreateShortcut(smLnk, exePath, installDir, icoPath);
                }

                onProgress(92, "Регистрация программы и деинсталлятора...");
                File.WriteAllText(uninstallBat,
                    "@echo off\r\n" +
                    "chcp 65001 >nul\r\n" +
                    "echo Removing VANTA Clips 2.0.0-test.1...\r\n" +
                    "set \"VANTA_UNINSTALL_ROOT=%~dp0\"\r\n" +
                    "powershell.exe -NoProfile -NonInteractive -Command \"try { $f=[IO.File]::Open((Join-Path $env:VANTA_UNINSTALL_ROOT '.runtime-use'),'OpenOrCreate','ReadWrite','None'); $f.Dispose() } catch { exit 1 }\"\r\n" +
                    "if errorlevel 1 (echo Close VANTA Clips and VANTA MCP first. & exit /b 1)\r\n" +
                    "del /f /q \"" + deskLnk + "\" 2>nul\r\n" +
                    "del /f /q \"" + smLnk + "\" 2>nul\r\n" +
                    "reg delete \"HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\VANTAClips2Test\" /f 2>nul\r\n" +
                    "rmdir /s /q \"" + Path.Combine(installDir, "vanta_backend") + "\" 2>nul\r\n" +
                    "rmdir /s /q \"" + Path.Combine(installDir, "frontend") + "\" 2>nul\r\n" +
                    "rmdir /s /q \"" + Path.Combine(installDir, ".venv") + "\" 2>nul\r\n" +
                    "del /f /q \"" + Path.Combine(installDir, "VANTA-Clips.exe") + "\" 2>nul\r\n" +
                    "del /f /q \"" + Path.Combine(installDir, "vanta.py") + "\" 2>nul\r\n" +
                    "del /f /q \"" + Path.Combine(installDir, "vanta_mcp.py") + "\" 2>nul\r\n" +
                    "del /f /q \"" + Path.Combine(installDir, "requirements.txt") + "\" 2>nul\r\n" +
                    "del /f /q \"" + Path.Combine(installDir, "vanta_icon.ico") + "\" 2>nul\r\n" +
                    "echo Done. Your personal data in %LOCALAPPDATA%\\VANTA Clips 2 TEST\\data was preserved.\r\n" +
                    "if /I not \"%~1\"==\"/S\" pause\r\n" +
                    "(goto) 2>nul & del /f /q \"%~f0\" & rmdir \"" + installDir + "\" 2>nul\r\n");

                if (registerUninstall)
                {
                    using (var key = Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\VANTAClips2Test"))
                    {
                        key.SetValue("DisplayName", "VANTA Clips 2.0.0-test.1");
                        key.SetValue("DisplayVersion", "2.0.0-test.1");
                        key.SetValue("Publisher", "VANTA Personal Studio");
                        key.SetValue("InstallLocation", installDir);
                        key.SetValue("DisplayIcon", exePath);
                        key.SetValue("UninstallString", "\"" + uninstallBat + "\"");
                        key.SetValue("NoModify", 1);
                        key.SetValue("NoRepair", 1);
                    }
                }
                onProgress(100, "Установка VANTA Clips 2.0.0-test.1 успешно завершена!");
            }
            catch (Exception ex)
            {
                File.AppendAllText(Path.Combine(data, "logs", "native.log"),
                    DateTime.Now.ToString("s") + " Setup " + ex.GetType().Name + Environment.NewLine);
                throw;
            }
        }

        private async Task RunInstallAsync(bool silent)
        {
            btnInstall.Enabled = false;
            string dir = txtDir.Text.Trim();
            bool desk = chkDesktop.Checked;
            bool sm = chkStartMenu.Checked;
            try
            {
                await Task.Run(() => PerformInstall(dir, desk, sm, true, (pct, msg) =>
                {
                    if (!silent)
                    {
                        Invoke(new Action(() => { progress.Value = Math.Min(100, pct); lblStatus.Text = msg; }));
                    }
                }));
                if (!silent)
                {
                    MessageBox.Show("VANTA Clips 2.0.0-test.1 успешно установлен!", "Установка завершена", MessageBoxButtons.OK, MessageBoxIcon.Information);
                    if (chkLaunch.Checked)
                    {
                        Process.Start(Path.Combine(dir, "VANTA-Clips.exe"));
                    }
                    Close();
                }
            }
            catch (Exception ex)
            {
                if (!silent)
                {
                    MessageBox.Show("Ошибка установки:\n" + ex.Message, "VANTA Clips 2.0.0-test.1 Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    btnInstall.Enabled = true;
                }
            }
        }

        [STAThread]
        static int Main(string[] args)
        {
            if (args.Length > 0 && args[0].Equals("/S", StringComparison.OrdinalIgnoreCase))
            {
                string dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "VANTA Clips 2 TEST");
                bool shortcuts = true;
                bool register = true;
                for (int i = 1; i < args.Length; i++)
                {
                    if (args[i].Equals("/NOSHORTCUTS", StringComparison.OrdinalIgnoreCase)) shortcuts = false;
                    else if (args[i].Equals("/NOREG", StringComparison.OrdinalIgnoreCase)) register = false;
                    else dir = args[i];
                }
                PerformInstall(dir, shortcuts, shortcuts, register, (p, m) => { });
                return 0;
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new SetupForm());
            return 0;
        }
    }
}
