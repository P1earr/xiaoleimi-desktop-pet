using System;
using System.IO;
using System.Windows.Forms;
using System.Diagnostics;
using System.Reflection;
[assembly: AssemblyTitle("小蕾米")]
[assembly: AssemblyProduct("小蕾米桌宠")]
[assembly: AssemblyVersion("1.0.1.0")]
class Launcher {
    [STAThread] static void Main(string[] args) {
        var root = AppDomain.CurrentDomain.BaseDirectory;
        var option = args.Length == 1 && (args[0] == "--startup" || args[0] == "--restart") ? " "+args[0] : "";
        try {
            Process.Start(new ProcessStartInfo(Path.Combine(root, @"runtime\pythonw.exe"), "-B -m python_pet.wpf"+option) {
                WorkingDirectory=root, UseShellExecute=false, CreateNoWindow=true
            });
        } catch (Exception e) {
            MessageBox.Show("无法启动，请重新安装小蕾米。\n"+e.Message,"小蕾米");
        }
    }
}
