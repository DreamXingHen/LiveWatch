using System;
using System.IO;
using System.Windows.Forms;
using System.Diagnostics;

internal static class Launcher {
    [STAThread]
    private static int Main(string[] args) {
        string root=AppDomain.CurrentDomain.BaseDirectory;
        string python=Path.Combine(root, @"runtime\python\pythonw.exe");
        string panel=Path.Combine(root, @"run.pyw");
        if (!File.Exists(python)) python=Path.Combine(root, @".venv\Scripts\pythonw.exe");
        if (!File.Exists(python) || !File.Exists(panel)) {
            MessageBox.Show("缺少面板运行文件。请完整解压 LiveWatch-Windows-x64.zip。源码开发环境见 setup/README.md。", "LiveWatch");
            return 1;
        }
        try {
            var start = new ProcessStartInfo(python, "-B -E -s \"" + panel + "\"") {
                WorkingDirectory=root, UseShellExecute=false, CreateNoWindow=true
            };
            Process.Start(start);
            if (Array.IndexOf(args, "--bridge") >= 0) {
                start.Arguments="-B -E -s -m dsh_live_watch.wake.bridge";
                Process.Start(start);
            }
            return 0;
        } catch (Exception ex) {
            MessageBox.Show(ex.Message, "LiveWatch 启动失败");
            return 1;
        }
    }
}
