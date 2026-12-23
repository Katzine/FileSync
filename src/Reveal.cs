using System;
using System.IO;
using System.Text;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Web.Script.Serialization;

class Reveal {
    [DllImport("shell32.dll",CharSet=CharSet.Unicode)]
    static extern int SHParseDisplayName(string name,IntPtr bind,out IntPtr pidl,uint attrs,out uint result);
    [DllImport("shell32.dll")]
    static extern int SHOpenFolderAndSelectItems(IntPtr pidl,uint count,IntPtr children,uint flags);
    [DllImport("shell32.dll")] static extern int SHGetIDListFromObject([MarshalAs(UnmanagedType.IUnknown)] object item,out IntPtr pidl);
    [DllImport("ole32.dll")] static extern int CoInitializeEx(IntPtr reserved,uint flags);
    [DllImport("ole32.dll")] static extern void CoUninitialize();
    static string S(Dictionary<string,object> r,string k) { return r.ContainsKey(k)?Convert.ToString(r[k]):""; }
    static object Find(dynamic folder,string name) {
        var exact=new List<object>();var insensitive=new List<object>();
        foreach(dynamic item in folder.Items()) {
            string n=(string)item.Name;
            if(n==name)exact.Add(item);
            if(String.Equals(n,name,StringComparison.OrdinalIgnoreCase))insensitive.Add(item);
        }
        var found=exact.Count>0?exact:insensitive;
        if(found.Count!=1)throw new IOException("Item unavailable or ambiguous: "+name);
        return found[0];
    }
    [STAThread] static int Main() {
        Console.InputEncoding=new UTF8Encoding(false);Console.OutputEncoding=new UTF8Encoding(false);
        var json=new JavaScriptSerializer();
        int init=CoInitializeEx(IntPtr.Zero,2);
        try {
            var r=json.Deserialize<Dictionary<string,object>>(Console.In.ReadToEnd());
            string path=S(r,"path"),device=S(r,"device");
            object shellItem=null;
            if(device!="") {
                dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("Shell.Application"));
                dynamic item=Find(shell.NameSpace(17),device);
                string identity=S(r,"deviceId");
                if(identity!="" && ((string)item.Path).IndexOf(identity,StringComparison.OrdinalIgnoreCase)<0)
                    throw new IOException("The connected phone is not the one used in this comparison.");
                foreach(string part in path.Split(new[]{'\\','/'},StringSplitOptions.RemoveEmptyEntries)) {
                    if(part=="."||part=="..")throw new ArgumentException("Invalid path");
                    item=Find(item.GetFolder,part);
                }
                path=(string)item.Path;
                shellItem=(object)item;
            } else if(!File.Exists(path)&&!Directory.Exists(path))throw new FileNotFoundException("The item no longer exists.",path);
            IntPtr pidl;uint attrs;
            if(shellItem!=null)Marshal.ThrowExceptionForHR(SHGetIDListFromObject(shellItem,out pidl));
            else Marshal.ThrowExceptionForHR(SHParseDisplayName(path,IntPtr.Zero,out pidl,0,out attrs));
            try {
                if(!r.ContainsKey("resolveOnly")||!(bool)r["resolveOnly"])
                    Marshal.ThrowExceptionForHR(SHOpenFolderAndSelectItems(pidl,0,IntPtr.Zero,0));
            } finally {Marshal.FreeCoTaskMem(pidl);}
            Console.Write(json.Serialize(new {ok=true,path=path}));return 0;
        } catch(Exception e) {Console.Write(json.Serialize(new {ok=false,error=e.Message}));return 1;}
        finally {if(init>=0)CoUninitialize();}
    }
}
