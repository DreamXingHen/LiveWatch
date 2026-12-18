using System;
using System.IO;
using System.IO.Compression;
using System.Collections.Generic;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Threading;

internal sealed class Asset {
    public long Size;
    public string Hash, Path;
}
internal sealed class Component {
    internal string Id, FileName, Hash;
    internal long Size;
    internal List<Asset> Files = new List<Asset>();
    internal bool Ready;
    internal long Expanded { get { return Files.Sum(f => f.Size); } }
}

internal sealed class Installer {
    internal readonly string Root, App, Cache, Selection;
    internal readonly List<Component> Parts = new List<Component>();
    internal const string Tag = "v2026.12.18-lite.1";
    internal string Source { get { return "https://github.com/DreamXingHen/"+App+"/releases/download/"+Tag+"/"; } }
    internal Action<string,int> Report = delegate {};
    internal CancellationToken Token;
    internal Installer(string app) {
        App = app;
        Root = AppDomain.CurrentDomain.BaseDirectory;
        Cache = Path.Combine(Root, ".setup");
        Selection = Path.Combine(Cache, "selected.txt");
        Component part = null;
        using (var sr = new StreamReader(Assembly.GetExecutingAssembly().GetManifestResourceStream("components.tsv"))) {
            string line;
            while ((line = sr.ReadLine()) != null) {
                var a = line.Split('\t');
                if (line.StartsWith("@")) {
                    part = new Component {Id=a[0].Substring(1), FileName=a[1], Size=long.Parse(a[2]), Hash=a[3]};
                    Parts.Add(part);
                } else {
                    string path = Path.GetFullPath(Path.Combine(Root, a[2]));
                    if (!path.StartsWith(Root,StringComparison.OrdinalIgnoreCase)) throw new InvalidDataException(a[2]);
                    part.Files.Add(new Asset {Path=path, Size=long.Parse(a[0]), Hash=a[1]});
                }
            }
        }
    }
    internal static string Mb(long n) { return (n/1048576.0).ToString("0.#")+" MiB"; }
    [ThreadStatic] static byte[] buffer;
    internal static string Digest(Stream input, CancellationToken token) {
        using (var h = SHA256.Create()) {
            byte[] b = buffer ?? (buffer = new byte[131072]);
            int n;
            while ((n=input.Read(b,0,b.Length))>0) {
                token.ThrowIfCancellationRequested();
                h.TransformBlock(b,0,n,b,0);
            }
            h.TransformFinalBlock(b,0,0);
            return BitConverter.ToString(h.Hash).Replace("-","").ToLowerInvariant();
        }
    }
    bool Matches(Asset f, bool deep) {
        var file = new FileInfo(f.Path);
        if (!file.Exists || file.Length!=f.Size) return false;
        if (!deep) return true;
        using (var stream=file.OpenRead()) return Digest(stream,Token)==f.Hash;
    }
    internal void Scan(bool deep) {
        foreach (var part in Parts) {
            part.Ready = false;
            if (deep) Report("正在校验 "+part.FileName,0);
            part.Ready = part.Files.All(f => Matches(f,deep));
        }
    }
    internal bool CanStart() {
        if (!Parts[0].Ready) return false;
        if (Parts.All(p=>p.Ready)) return true;
        if (!File.Exists(Selection)) return false;
        var ids=File.ReadAllLines(Selection);
        return ids.Contains("runtime") && Parts.All(p=>p.Ready || !ids.Contains(p.Id));
    }
    internal string Local(Component p, string folder) {
        if (!string.IsNullOrEmpty(folder)) return Path.Combine(folder,p.FileName);
        string next=Path.Combine(Root,p.FileName);
        if (File.Exists(next)) return next;
        string path=Path.Combine(Root,"packages",p.FileName);
        return File.Exists(path) ? path : null;
    }
    void Download(Component p, string file) {
        long pos = File.Exists(file) ? new FileInfo(file).Length : 0;
        if (pos==p.Size) return;
        if (pos>p.Size) pos=0;
        Report("连接 GitHub · "+p.FileName,0);
        // The in-box compiler may target an older framework. Use the system TLS policy.
        ServicePointManager.SecurityProtocol=SecurityProtocolType.SystemDefault;
        var req=(HttpWebRequest)WebRequest.Create(Source+p.FileName);
        req.UserAgent=App+"-Setup/1.0";
        req.Timeout=30000;
        req.ReadWriteTimeout=30000;
        if (pos>0) req.AddRange(pos);
        using (Token.Register(req.Abort))
        using (var resp=(HttpWebResponse)req.GetResponse()) {
            if (resp.ResponseUri.Scheme!="https") throw new InvalidDataException("下载地址必须使用 HTTPS");
            if (resp.StatusCode == HttpStatusCode.OK) pos=0;
            else if (resp.StatusCode!=HttpStatusCode.PartialContent ||
                     resp.Headers["Content-Range"]!="bytes "+pos+"-"+(p.Size-1)+"/"+p.Size)
                throw new InvalidDataException("服务器未返回正确的续传范围");
            if (resp.ContentLength>=0 && resp.ContentLength!=p.Size-pos)
                throw new InvalidDataException("服务器返回的文件长度不匹配");
            using (var output=new FileStream(file,pos>0?FileMode.Append:FileMode.Create,FileAccess.Write,FileShare.None))
            using (var stream=resp.GetResponseStream()) {
                byte[] buf=buffer ?? (buffer = new byte[131072]);
                int count;
                while ((count=stream.Read(buf,0,buf.Length))>0) {
                    Token.ThrowIfCancellationRequested();
                    pos+=count;
                    if (pos>p.Size) throw new InvalidDataException("下载文件过大");
                    output.Write(buf,0,count);
                    Report(p.FileName+"   "+Mb(pos)+" / "+Mb(p.Size),(int)(pos*100/p.Size));
                }
                if (pos!=p.Size) throw new EndOfStreamException("下载中断，请重试续传");
            }
        }
    }
    void CheckParents(string path) {
        for (var dir=new DirectoryInfo(path);dir!=null && dir.FullName.Length>=Root.Length;dir=dir.Parent) {
            if (dir.Exists && (dir.Attributes & FileAttributes.ReparsePoint)!=0)
                throw new IOException("请使用实际目录，不能向链接写入组件："+dir.FullName);
        }
    }
    void Install(Component p, string folder) {
        string local=Local(p,folder);
        string file=local ?? Path.Combine(Cache,p.FileName+".part");
        if (local!=null && !File.Exists(file)) throw new FileNotFoundException("缺少离线组件 "+p.FileName);
        long need=p.Expanded+(local==null ? p.Size-(File.Exists(file)?Math.Min(p.Size,new FileInfo(file).Length):0) : 0);
        var drive=new DriveInfo(Path.GetPathRoot(Root));
        if (drive.AvailableFreeSpace<need) throw new IOException("可用空间不足，当前组件预计需要 "+Mb(need));
        if (local==null) Download(p,file);
        Report("校验 SHA-256 · "+p.FileName,0);
        bool bad=false;
        try {
            using (var input=File.OpenRead(file)) {
                if (input.Length!=p.Size || Digest(input,Token)!=p.Hash) {
                    bad=true;
                    throw new InvalidDataException(p.FileName+" 校验失败，请重新下载正确版本。");
                }
                input.Position=0;
                using (var zip=new ZipArchive(input,ZipArchiveMode.Read)) {
                    if (zip.Entries.Count!=p.Files.Count) throw new InvalidDataException(p.FileName);
                    for (int i=0;i<p.Files.Count;i++) {
                        Token.ThrowIfCancellationRequested();
                        Asset f=p.Files[i];
                        var item=zip.Entries[i];
                        if (Path.GetFullPath(Path.Combine(Root,item.FullName))!=f.Path || item.Length!=f.Size)
                            throw new InvalidDataException(item.FullName);
                        Report("部署 "+p.FileName+"   "+(i+1)+" / "+p.Files.Count,100*i/p.Files.Count);
                        string dir=Path.GetDirectoryName(f.Path);
                        CheckParents(dir);
                        if (Matches(f,true)) continue;
                        Directory.CreateDirectory(dir);
                        string temp=Path.Combine(Cache,Guid.NewGuid().ToString("N")+".tmp");
                        try {
                            using (var src=item.Open())
                            using (var dest=new FileStream(temp,FileMode.CreateNew,FileAccess.Write)) {
                                byte[] buf=buffer ?? (buffer = new byte[131072]);
                                int n;
                                while ((n=src.Read(buf,0,buf.Length))>0) {
                                    Token.ThrowIfCancellationRequested();
                                    dest.Write(buf,0,n);
                                }
                            }
                            if (!Matches(new Asset{Path=temp,Size=f.Size,Hash=f.Hash},true)) throw new InvalidDataException(item.FullName);
                            if (File.Exists(f.Path)) File.Replace(temp,f.Path,null);
                            else File.Move(temp,f.Path);
                        } finally { if (File.Exists(temp)) File.Delete(temp); }
                    }
                }
            }
            p.Ready=true;
        } finally { if (local==null && (bad || p.Ready)) File.Delete(file); }
    }
    internal void Apply(Component[] selected, string folder) {
        CheckParents(Cache);
        Directory.CreateDirectory(Cache);
        foreach (var p in selected.Where(x=>!x.Ready)) Install(p,folder);
        File.WriteAllLines(Selection, Parts.Where(p=>p.Ready).Select(p=>p.Id));
    }
}
