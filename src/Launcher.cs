using System;
using System.IO;
using System.Diagnostics;
using System.Windows.Forms;
class Launcher {
    [STAThread] static void Main() {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "Python", "Python313", "pythonw.exe");
        if (!File.Exists(python)) { MessageBox.Show("Python 3.13 with Tk is required. Run src\\app.py with Python.", "FileSync"); return; }
        Process.Start(new ProcessStartInfo(python, "\"" + Path.Combine(root, "src", "app.py") + "\"") { WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true });
    }
}
