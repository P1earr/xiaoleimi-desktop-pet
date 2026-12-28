using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

internal static class RestartPet
{
    [STAThread]
    private static void Main()
    {
        string folder = AppDomain.CurrentDomain.BaseDirectory;
        string launcher = Path.Combine(folder, "Start-Pet.cmd");
        try
        {
            if (!File.Exists(launcher))
                throw new IOException("请将重启程序放在桌宠项目目录中。");

            using (Process.Start(new ProcessStartInfo(launcher, "--restart") {
                WorkingDirectory = folder,
                UseShellExecute = true,
                WindowStyle = ProcessWindowStyle.Hidden
            })) { }
        }
        catch (Exception error)
        {
            MessageBox.Show(error.Message, "重启桌宠", MessageBoxButtons.OK, MessageBoxIcon.Warning);
        }
    }
}
