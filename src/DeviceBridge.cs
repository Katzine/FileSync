using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Collections.Generic;
using System.Web.Script.Serialization;
using MediaDevices;

class DeviceBridge {
    static string S(Dictionary<string,object> r,string k) { return r.ContainsKey(k)?Convert.ToString(r[k]):""; }
    static object Info(MediaDevice d,string path) {
        // This bundled GetFileInfo resolves both files and storage objects.
        // Only resolve the path once for both file and directory metadata.
        MediaFileInfo f;
        try { f=d.GetFileInfo(path); }
        catch(FileNotFoundException) { return null; }
        if ((f.Attributes & (MediaFileAttributes.Directory | MediaFileAttributes.Object))!=0)
            return new { directory=true,size=0L,mtime=0L };
        return new { directory=false,size=f.Length,mtime=f.LastWriteTime.HasValue?(f.LastWriteTime.Value.ToUniversalTime().Ticks-621355968000000000L)/10000:0L };
    }
    static MediaDevice connected;
    static string connectedName;
    static bool overwriteAttempted;
    static void Reset() {
        if(connected!=null) { try { connected.Disconnect(); } catch {} try { connected.Dispose(); } catch {} }
        connected=null;connectedName=null;
    }
    static Action<long,long> ProgressReporter(JavaScriptSerializer json) {
        var timer=System.Diagnostics.Stopwatch.StartNew();
        bool first=true;
        return (count,total) => {
            if(total<=0 || count>total)return;
            if(timer.ElapsedMilliseconds<500 && !(total>=64L*1024*1024 && (first || count==total)))return;
            first=false;
            timer.Restart();
            Console.WriteLine(json.Serialize(new {progress=count,total=total}));
            Console.Out.Flush();
        };
    }
    static object Request(Dictionary<string,object> r,JavaScriptSerializer json) {
        string op=S(r,"op");
        object requested;
        Action<long,long> progress=r.TryGetValue("reportProgress",out requested) && object.Equals(requested,true)
            ? ProgressReporter(json) : null;
        if(op=="devices") {
            var found=MediaDevice.GetDevices().ToList();
            try { return found.Select(item=>new {name=item.FriendlyName,id=item.DeviceId}).ToArray(); }
            finally { foreach(var item in found)if(item!=connected)item.Dispose(); }
        }
        if(connected==null || connectedName!=S(r,"device")) {
            Reset();
            var found=MediaDevice.GetDevices().ToList();
            try {
                var matches=found.Where(item=>item.FriendlyName==S(r,"device")).ToList();
                if(matches.Count!=1)throw new IOException("Windows cannot access the selected phone storage, or its name is ambiguous. The phone may still be connected by USB.");
                connected=matches[0];connectedName=S(r,"device");connected.Connect();
                if(connected.GetDirectories("\\").Length==0)throw new IOException("Phone storage unavailable. Unlock it and enable USB file transfer.");
            } finally { foreach(var item in found)if(item!=connected)item.Dispose(); }
        }
        var d=connected;
        if(S(r,"deviceId")!="" && d.DeviceId!=S(r,"deviceId"))throw new IOException("A different phone has this name; reconnect the original device.");
        string path=S(r,"path");object result=null;
                        switch(op) {
                        case "folders":
                            result=d.GetDirectoryInfo(path).EnumerateDirectories().Select(f=>new {name=f.Name,directory=true}).ToArray(); break;
                        case "list":
                            result=d.GetDirectoryInfo(path).EnumerateFileSystemInfos().Select(f=>new {name=f.Name,directory=path=="\\" || (f.Attributes & MediaFileAttributes.Directory)!=0}).ToArray(); break;
                        case "metadata":
                            result=d.GetDirectoryInfo(path).EnumerateFileSystemInfos().Select(f=>new {
                                name=f.Name,
                                directory=path=="\\" || (f.Attributes & MediaFileAttributes.Directory)!=0,
                                size=f.Length,
                                mtime=f.LastWriteTime.HasValue?(f.LastWriteTime.Value.ToUniversalTime().Ticks-621355968000000000L)/10000:0L
                            }).ToArray(); break;
                        case "stat":
                            result=Info(d,path);
                            if(result==null && d.GetDirectories("\\").Length==0) throw new IOException("Phone storage disconnected during inspection.");
                            break;
                        case "download":
                            using(var stream=new FileStream(S(r,"local"),FileMode.CreateNew,FileAccess.Write)) d.DownloadFile(path,stream,progress);
                            result=true;break;
                        case "overwrite":
                            if(String.IsNullOrEmpty(S(r,"deviceId")))throw new ArgumentException("Missing phone ID");
                            overwriteAttempted=true;
                            FileStream source;
                            try {source=File.OpenRead(S(r,"local"));}
                            catch(IOException error) {throw new MediaSourceException(error.Message);}
                            catch(UnauthorizedAccessException error) {throw new MediaSourceException(error.Message);}
                            using(var stream=source)
                                result=d.TryOverwriteAndroidFile(path,stream,Convert.ToUInt64(r["expectedSize"]),progress);
                            break;
                        case "upload":
                            // UploadFile already checks both files and folders in a single pass.
                            using(var stream=File.OpenRead(S(r,"local")))d.UploadFile(stream,path,progress);
                            result=true;break;
                        case "mkdir": d.CreateDirectory(path); result=true;break;
                        case "delete-file": d.DeleteFile(path);result=true;break;
                        case "delete-dir": d.DeleteDirectory(path,false);result=true;break;
                        case "rename": d.RenameFileWithoutOverwrite(path,S(r,"name"));result=true;break;
                        default:throw new ArgumentException("Unknown operation");
                        }
        return result;
    }
    sealed class MediaSourceException : IOException {
        public MediaSourceException(string detail) : base(detail) {}
    }
    [STAThread] static int Main(string[] args) {
        Console.InputEncoding=new UTF8Encoding(false);Console.OutputEncoding=new UTF8Encoding(false);
        var json=new JavaScriptSerializer {MaxJsonLength=Int32.MaxValue};
        bool persistent=args.Contains("--server");
        try {
            do {
                string input=persistent?Console.ReadLine():Console.In.ReadToEnd();
                if(input==null)break;
                overwriteAttempted=false;
                try {
                    var result=Request(json.Deserialize<Dictionary<string,object>>(input),json);
                    Console.WriteLine(json.Serialize(new {ok=true,result=result}));
                } catch(MediaDevices.Internal.PhoneSpaceException ex) {
                    Reset();Console.WriteLine(json.Serialize(new {ok=false,error=ex.Message,noSpace=true}));
                } catch(MediaDevices.Internal.TransferItemChangedException ex) {
                    Reset();Console.WriteLine(json.Serialize(new {ok=false,error=ex.Message,itemChanged=true}));
                } catch(MediaSourceException ex) {
                    Reset();Console.WriteLine(json.Serialize(new {ok=false,error=ex.Message,sourceError=true}));
                } catch(Exception ex) {
                    Reset();Console.WriteLine(json.Serialize(new {ok=false,error=ex.Message,overwriteNotStarted=!overwriteAttempted}));
                }
                Console.Out.Flush();
            } while(persistent);
            return 0;
        } finally {Reset();}
    }
}
