// mkV7.8 一键启动器（编译产物：mkV7.8.exe，双击即启动面板，已在运行则自动聚焦不重复开）
// 重编译：csc /target:winexe /codepage:65001 /win32icon:"miniworldLauncher\.Polaris_v1\Resource\World.ico" /out:mkV7.8.exe mkV7.8.cs
// 换电脑使用：把本程序放进项目文件夹（含 panel\main.py 的目录）即可；或改 DEFAULT_ROOT 后重新编译。
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;

static class MkV78
{
    const string TITLE = "迷你世界沙盒多开面板";                            // 面板窗口标题（单实例检测用）
    const string DEFAULT_ROOT = @"c:\Users\46723\Downloads\mnsj";           // 编译时的项目路径（桌面运行时使用）

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern IntPtr FindWindowW(string cls, string title);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    static extern int MessageBoxW(IntPtr h, string text, string caption, uint type);

    [STAThread]
    static void Main()
    {
        string exeDir = Path.GetDirectoryName(Process.GetCurrentProcess().MainModule.FileName);
        string root = FindRoot(exeDir);
        if (root == null)
        {
            MessageBoxW(IntPtr.Zero, "未找到项目文件夹（需包含 panel\\main.py）。\n\n请把 mkV7.8.exe 放进 mnsj 文件夹后再运行，\n或改源码里的默认路径后重新编译。", "mkV7.8 - 启动失败", 0x10);
            return;
        }
        IntPtr h = FindWindowW(null, TITLE);                               // 已在运行 → 聚焦到前台
        if (h != IntPtr.Zero)
        {
            ShowWindow(h, 9);                                              // SW_RESTORE
            SetForegroundWindow(h);
            return;
        }
        string pyw = Path.Combine(root, @".venv\Scripts\pythonw.exe");
        if (!File.Exists(pyw)) pyw = Path.Combine(root, @"venv\Scripts\pythonw.exe");
        if (!File.Exists(pyw))                                             // 环境未安装 → 询问是否自动一键适配
        {
            if (MessageBoxW(IntPtr.Zero, "未检测到运行环境（.venv）。\n是否现在执行【一键适配】自动安装？\n（需要联网，约 3~5 分钟）", "mkV7.8", 0x24) == 6)
            {
                string bat = Path.Combine(root, "一键适配.cmd");
                if (File.Exists(bat)) Process.Start(new ProcessStartInfo(bat) { UseShellExecute = true, WorkingDirectory = root });
                else MessageBoxW(IntPtr.Zero, "缺少 一键适配.cmd，请手动运行 setup_env.bat。", "mkV7.8", 0x10);
            }
            return;
        }
        ProcessStartInfo psi = new ProcessStartInfo();                     // 无窗口启动面板（其后由面板自动完成环境适配）
        psi.FileName = pyw;
        psi.Arguments = "-B -X utf8 \"" + Path.Combine(root, "panel", "main.py") + "\"";
        psi.WorkingDirectory = Path.Combine(root, "panel");
        psi.UseShellExecute = false;
        psi.CreateNoWindow = true;
        Process.Start(psi);
    }

    static string FindRoot(string exeDir)                                  // ① 本程序在项目内(或下级目录) ② 编译时默认路径
    {
        string d = exeDir;
        for (int i = 0; i < 3 && d != null; i++)
        {
            if (File.Exists(Path.Combine(d, @"panel\main.py"))) return d;
            d = Path.GetDirectoryName(d);
        }
        if (File.Exists(Path.Combine(DEFAULT_ROOT, @"panel\main.py"))) return DEFAULT_ROOT;
        return null;
    }
}