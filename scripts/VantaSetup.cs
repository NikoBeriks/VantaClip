using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading.Tasks;
using System.Windows.Forms;
using Microsoft.Win32;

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
            Text = "Установка VANTA Clips 1.0 Personal";
            Size = new Size(540, 390);
            StartPosition = FormStartPosition.CenterScreen;
            FormBorderStyle = FormBorderStyle.FixedDialog;
            MaximizeBox = false;
            BackColor = Color.FromArgb(10, 12, 18);
            ForeColor = Color.FromArgb(238, 242, 249);
            Font = new Font("Segoe UI", 9.5f);

            var lblTitle = new Label
            {
                Text = "VANTA CLIPS 1.0 PERSONAL",
                Font = new Font("Segoe UI", 16, FontStyle.Bold),
                ForeColor = Color.White,
                Location = new Point(24, 20),
                AutoSize = true
            };
            var lblSub = new Label
            {
                Text = "Персональный ИИ-монтажёр для Twitch, TikTok, Shorts и Reels.\nВаши настройки, профиль и шаблоны сохраняются при обновлении.",
                ForeColor = Color.FromArgb(156, 168, 188),
                Location = new Point(24, 56),
                Size = new Size(480, 42)
            };

            var lblDir = new Label { Text = "Папка установки:", Location = new Point(24, 112), AutoSize = true };
            txtDir = new TextBox
            {
                Text = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "VANTA Clips"),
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
            sc.Description = "VANTA Clips 1.0 Personal — AI Auto-Clipper";
            if (File.Exists(iconPath)) sc.IconLocation = iconPath;
            sc.Save();
        }

        public static void PerformInstall(string installDir, bool desktopShortcut, bool startMenuShortcut, Action<int, string> onProgress)
        {
            onProgress(10, "Подготовка каталога установки...");
            Directory.CreateDirectory(installDir);

            string tempZip = Path.Combine(Path.GetTempPath(), "vanta_payload_" + Guid.NewGuid().ToString("N") + ".zip");
            try
            {
                onProgress(25, "Распаковка файлов VANTA Clips...");
                using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("vanta_payload.zip"))
                {
                    if (stream == null) throw new Exception("Встроенный архив приложения не найден.");
                    using (var fs = File.Create(tempZip)) stream.CopyTo(fs);
                }

                using (var archive = ZipFile.OpenRead(tempZip))
                {
                    int total = Math.Max(1, archive.Entries.Count);
                    int i = 0;
                    foreach (var entry in archive.Entries)
                    {
                        i++;
                        if (string.IsNullOrEmpty(entry.Name)) continue;
                        // Preserve user data on upgrade
                        if (entry.FullName.StartsWith("vanta_data", StringComparison.OrdinalIgnoreCase) ||
                            entry.FullName.Equals("portable.flag", StringComparison.OrdinalIgnoreCase))
                        {
                            continue;
                        }
                        string dest = Path.Combine(installDir, entry.FullName.Replace('/', Path.DirectorySeparatorChar));
                        Directory.CreateDirectory(Path.GetDirectoryName(dest));
                        entry.ExtractToFile(dest, true);
                        if (i % 15 == 0)
                        {
                            onProgress(25 + (int)(50.0 * i / total), "Копирование: " + entry.Name);
                        }
                    }
                }

                string exePath = Path.Combine(installDir, "VANTA-Clips.exe");
                string icoPath = Path.Combine(installDir, "vanta_icon.ico");
                string uninstallBat = Path.Combine(installDir, "Uninstall-VANTA-Clips.cmd");
                string deskLnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "VANTA Clips.lnk");
                string smLnk = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "VANTA Clips.lnk");

                onProgress(80, "Создание ярлыков Windows...");
                if (desktopShortcut)
                {
                    CreateShortcut(deskLnk, exePath, installDir, icoPath);
                }
                if (startMenuShortcut)
                {
                    CreateShortcut(smLnk, exePath, installDir, icoPath);
                }

                onProgress(90, "Регистрация программы и деинсталлятора...");
                File.WriteAllText(uninstallBat,
                    "@echo off\r\n" +
                    "chcp 65001 >nul\r\n" +
                    "echo Removing VANTA Clips...\r\n" +
                    "taskkill /F /IM VANTA-Clips.exe >nul 2>&1\r\n" +
                    "del /f /q \"" + deskLnk + "\" 2>nul\r\n" +
                    "del /f /q \"" + smLnk + "\" 2>nul\r\n" +
                    "reg delete \"HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\VANTAClips\" /f 2>nul\r\n" +
                    "rmdir /s /q \"" + Path.Combine(installDir, "vanta_backend") + "\" 2>nul\r\n" +
                    "rmdir /s /q \"" + Path.Combine(installDir, "frontend") + "\" 2>nul\r\n" +
                    "del /f /q \"" + Path.Combine(installDir, "VANTA-Clips.exe") + "\" 2>nul\r\n" +
                    "del /f /q \"" + Path.Combine(installDir, "vanta.py") + "\" 2>nul\r\n" +
                    "del /f /q \"" + Path.Combine(installDir, "requirements.txt") + "\" 2>nul\r\n" +
                    "del /f /q \"" + Path.Combine(installDir, "vanta_icon.ico") + "\" 2>nul\r\n" +
                    "echo Done. Your personal data in %LOCALAPPDATA%\\VANTA Clips\\data was preserved.\r\n" +
                    "if /I not \"%~1\"==\"/S\" pause\r\n" +
                    "(goto) 2>nul & del /f /q \"%~f0\" & rmdir \"" + installDir + "\" 2>nul\r\n");

                using (var key = Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\VANTAClips"))
                {
                    key.SetValue("DisplayName", "VANTA Clips 1.0 Personal");
                    key.SetValue("DisplayVersion", "1.0.0");
                    key.SetValue("Publisher", "VANTA Personal Studio");
                    key.SetValue("InstallLocation", installDir);
                    key.SetValue("DisplayIcon", exePath);
                    key.SetValue("UninstallString", "\"" + uninstallBat + "\"");
                    key.SetValue("NoModify", 1);
                    key.SetValue("NoRepair", 1);
                }
                onProgress(100, "Установка успешно завершена!");
            }
            finally
            {
                try { if (File.Exists(tempZip)) File.Delete(tempZip); } catch { }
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
                await Task.Run(() => PerformInstall(dir, desk, sm, (pct, msg) =>
                {
                    if (!silent)
                    {
                        Invoke(new Action(() => { progress.Value = Math.Min(100, pct); lblStatus.Text = msg; }));
                    }
                }));
                if (!silent)
                {
                    MessageBox.Show("VANTA Clips 1.0 Personal успешно установлен!", "Установка завершена", MessageBoxButtons.OK, MessageBoxIcon.Information);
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
                    MessageBox.Show("Ошибка установки:\n" + ex.Message, "VANTA Clips Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
                    btnInstall.Enabled = true;
                }
            }
        }

        [STAThread]
        static int Main(string[] args)
        {
            if (args.Length > 0 && args[0].Equals("/S", StringComparison.OrdinalIgnoreCase))
            {
                string dir = args.Length > 1 ? args[1] : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "VANTA Clips");
                PerformInstall(dir, true, true, (p, m) => { });
                return 0;
            }
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new SetupForm());
            return 0;
        }
    }
}
