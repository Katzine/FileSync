using System;
using System.IO;
using System.Diagnostics;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("FileSync")]
[assembly: AssemblyProduct("FileSync")]

class Launcher {
    [STAThread] static void Main() {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string runtime = Path.Combine(root, "runtime");
        bool portable = Directory.Exists(runtime);
        string python = portable
            ? Path.Combine(runtime, "pythonw.exe")
            : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "Python", "Python313", "pythonw.exe");
        if (portable && !File.Exists(python)) { MessageBox.Show("Extract the complete FileSync ZIP, including the runtime folder.", "FileSync"); return; }
        if (!File.Exists(python)) { MessageBox.Show("Python 3.13 with Tk is required. Run src\\app.py with Python.", "FileSync"); return; }
        var start = new ProcessStartInfo(python, "-B \"" + Path.Combine(root, "src", "app.py") + "\"") { WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true };
        if (portable) {
            start.EnvironmentVariables["TCL_LIBRARY"] = Path.Combine(runtime, "tcl", "tcl8.6");
            start.EnvironmentVariables["TK_LIBRARY"] = Path.Combine(runtime, "tcl", "tk8.6");
            start.EnvironmentVariables.Remove("TCLLIBPATH");
        }
        Process.Start(start);
    }
}
