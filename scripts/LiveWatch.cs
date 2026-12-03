using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class LiveWatchLauncher
{
    [STAThread]
    private static void Main()
    {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(root, "runtime", "python", "pythonw.exe");
        string entry = Path.Combine(root, "run.pyw");
        if (!File.Exists(python) || !File.Exists(entry))
        {
            MessageBox.Show("请将 LiveWatch.exe 放在完整的 LiveWatch 便携目录中。", "LiveWatch");
            return;
        }
        try
        {
            var start = new ProcessStartInfo(python, "-B \"" + entry + "\"");
            start.WorkingDirectory = root;
            start.UseShellExecute = false;
            start.CreateNoWindow = true;
            Process.Start(start);
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "LiveWatch 启动失败");
        }
    }
}
