using System;
using System.IO;
using System.Drawing;
using System.Linq;
using System.Windows.Forms;
using System.Threading;
using System.Threading.Tasks;
using System.Diagnostics;
using System.Security.Cryptography;
using System.Text;

internal static class Bootstrap {
    internal static int Run(string app,string[] args) {
        bool live=app=="LiveWatch";
        bool cli=args.Contains("--verify") || args.Contains("--install-from") || args.Contains("--check") || args.Contains("--test-panel");
        string root=AppDomain.CurrentDomain.BaseDirectory;
        string key=BitConverter.ToString(SHA256.Create().ComputeHash(Encoding.UTF8.GetBytes(root.ToUpperInvariant())));
        try {
            bool first;
            using (var mutex=new Mutex(true,@"Local\PortableSetup-"+key,out first)) {
                if (!first) throw new IOException("组件管理正在运行，请先完成当前操作。");
                string entry=Path.Combine(root,live ? "run.pyw" : @"app\panel.py");
                if (!File.Exists(entry)) throw new IOException("缺少 "+entry+"。请将轻量包完整解压到可写目录后再运行。");
                var setup=new Installer(app);
                bool manage=args.Contains("--setup");
                setup.Scan(args.Contains("--verify") || args.Contains("--install-from"));
                if (args.Contains("--install-from")) {
                    string path=Path.GetFullPath(args[Array.IndexOf(args,"--install-from")+1]);
                    setup.Apply(args.Contains("--basic") ? setup.Parts.Take(1).ToArray() : setup.Parts.ToArray(),path);
                    return 0;
                }
                if (args.Contains("--verify") || args.Contains("--check"))
                    return (args.Contains("--basic") ? setup.Parts[0].Ready : setup.Parts.All(p=>p.Ready)) ? 0 : 2;
                if (manage || !setup.CanStart() || cli) {
                    Application.EnableVisualStyles();
                    Application.SetCompatibleTextRenderingDefault(false);
                    using (var panel=new SetupWindow(setup,manage)) {
                        if (cli) {
                            panel.Opacity=0;
                            panel.ShowInTaskbar=false;
                            panel.Shown+=(s,e)=>panel.BeginInvoke(new Action(panel.Close));
                        }
                        if (panel.ShowDialog()!=DialogResult.OK || manage || cli) return 0;
                    }
                }
                string python=Path.Combine(root,live ? @"runtime\python\pythonw.exe" : @"python\pythonw.exe");
                var start=new ProcessStartInfo(python,"-B \""+entry+"\"") {
                    WorkingDirectory=root, UseShellExecute=false, CreateNoWindow=true
                };
                Process.Start(start);
                if (live && args.Contains("--bridge")) {
                    start.Arguments="-B -m dsh_live_watch.wake.bridge";
                    Process.Start(start);
                }
            }
            return 0;
        } catch (Exception ex) {
            if (!cli) MessageBox.Show(ex.Message,app+" 启动失败",MessageBoxButtons.OK,MessageBoxIcon.Error);
            else Console.Error.WriteLine(ex.ToString());
            return 1;
        }
    }
}

internal sealed class SetupWindow : Form {
    readonly Installer setup;
    readonly bool manage;
    readonly CheckBox[] boxes=new CheckBox[3];
    readonly Label total=new Label(), status=new Label();
    readonly ProgressBar bar=new ProgressBar();
    readonly Button apply=new Button(), offline=new Button(), verify=new Button(), cancel=new Button();
    CancellationTokenSource running;
    readonly Stopwatch timer=Stopwatch.StartNew();
    internal SetupWindow(Installer s,bool manager) {
        setup=s;
        manage=manager;
        Text=s.App+" · 组件管理";
        Font=new Font("Microsoft YaHei UI",10);
        AutoScaleMode=AutoScaleMode.Font;
        StartPosition=FormStartPosition.CenterScreen;
        FormBorderStyle=FormBorderStyle.FixedDialog;
        MaximizeBox=false;
        BackColor=Color.White;
        ClientSize=new Size(630,408);
        var title=new Label {Text=manager?"管理本机组件":"选择要安装的功能", Font=new Font(Font.FontFamily,16,FontStyle.Bold)};
        Add(title,24,18,580,38);
        Add(new Label {Text=s.App=="LiveWatch"?"只选基础环境即可采集画面。语音和视觉可分别补装。":"仅局域网收发或实时互连，只选基础环境即可。合成需安装下方两项。"},25,60,596,28);
        for (int i=0;i<3;i++) {
            boxes[i]=new CheckBox {Checked=true};
            Add(boxes[i],28,96+i*38,582,34);
            boxes[i].CheckedChanged+=Changed;
        }
        total.ForeColor=Color.FromArgb(15,85,157);
        Add(total,26,219,590,25);
        Add(bar,27,251,574,12);
        Add(status,26,277,580,60);
        status.Text="优先读取同目录或 packages 文件夹中的 ZIP，缺少时从 GitHub 下载。";
        Add(verify,26,348,110,38);
        Add(offline,146,348,136,38);
        Add(cancel,322,348,90,38);
        Add(apply,422,348,180,38);
        verify.Text="完整校验";
        offline.Text="选离线包目录";
        cancel.Text="关闭";
        apply.FlatStyle=FlatStyle.Flat;
        apply.BackColor=total.ForeColor;
        apply.ForeColor=Color.White;
        apply.Click+=(o,e)=>RunAction(false,null);
        verify.Click+=(o,e)=>RunAction(true,null);
        offline.Click+=(o,e)=>{
            using (var dlg=new FolderBrowserDialog {Description="选择包含未解压组件 ZIP 的目录（仅使用本地文件）"}) {
                if (dlg.ShowDialog(this)==DialogResult.OK) RunAction(false,dlg.SelectedPath);
            }
        };
        cancel.Click+=(o,e)=>Close();
        FormClosing+=(o,e)=>{
            if (running!=null) {
                e.Cancel=true;
                running.Cancel();
                status.Text="正在取消，已下载的数据将保留。";
            }
        };
        setup.Report=Progress;
        RefreshParts();
    }
    void Add(Control c,int x,int y,int w,int h) {
        c.SetBounds(x,y,w,h);
        Controls.Add(c);
    }
    void RefreshParts() {
        string[] names=setup.App=="LiveWatch"
            ? new[]{"基础环境  ·  控制面板、视频采集","语音  ·  唤醒、转录、声纹","视觉  ·  本地画面分析"}
            : new[]{"基础环境  ·  控制面板、局域网通讯","合成引擎  ·  推理依赖","合成模型  ·  Qwen3-TTS"};
        for (int i=0;i<3;i++) {
            var p=setup.Parts[i];
            boxes[i].Text=names[i]+"     "+(p.Ready?"已安装":"待安装或修复   "+Installer.Mb(p.Size));
            boxes[i].Enabled=i!=0 && !p.Ready;
            if (p.Ready) boxes[i].Checked=true;
        }
        Changed(null,null);
    }
    Component[] Selected() {
        return setup.Parts.Where((p,i)=>boxes[i].Checked).ToArray();
    }
    void Changed(object sender, EventArgs e) {
        if (setup.App!="LiveWatch" && (sender==boxes[1] || sender==boxes[2])) {
            int other=sender==boxes[1]?2:1;
            if (!setup.Parts[other].Ready) boxes[other].Checked=((CheckBox)sender).Checked;
        }
        var missing=Selected().Where(p=>!p.Ready).ToArray();
        long size=missing.Where(p=>setup.Local(p,null)==null).Sum(p=>p.Size);
        total.Text="预计下载 "+Installer.Mb(size)+"     ·     展开约 "+Installer.Mb(missing.Sum(p=>p.Expanded));
        apply.Text=missing.Length==0 ? (manage?"完成":"启动软件") : (manage?"一键安装":"一键安装并启动");
        offline.Enabled=missing.Length>0;
    }
    void Progress(string message,int percent) {
        if (timer.ElapsedMilliseconds<100) return;
        timer.Restart();
        BeginInvoke(new Action(()=>{status.Text=message; bar.Value=percent;}));
    }
    async void RunAction(bool check,string folder) {
        var selected=Selected();
        bool changed=selected.Any(p=>!p.Ready);
        running=new CancellationTokenSource();
        setup.Token=running.Token;
        apply.Enabled=offline.Enabled=verify.Enabled=false;
        foreach (var box in boxes) box.Enabled=false;
        cancel.Text="取消";
        bool ok=false;
        string result="";
        try {
            await Task.Run(()=>{if (check) setup.Scan(true); else setup.Apply(selected,folder);});
            ok=!check;
            result=setup.Parts.All(p=>p.Ready) ? "全部组件校验通过。" : "已更新状态。勾选缺失或损坏的项目即可安装或修复。";
        } catch (Exception ex) {
            result=running.IsCancellationRequested ? "操作已取消，可继续安装。" : "操作失败："+ex.Message;
            if (ex is System.Net.WebException && !running.IsCancellationRequested)
                result+="\n请确认 GitHub Release "+Installer.Tag+" 已发布，且当前网络能访问附件。";
            if (!running.IsCancellationRequested) MessageBox.Show(this,result+"\n请检查网络、磁盘和文件占用，或选择离线包目录。",Text);
        } finally {
            running.Dispose();
            running=null;
            status.Text=result;
            bar.Value=ok?100:0;
            apply.Enabled=verify.Enabled=true;
            cancel.Text="关闭";
            RefreshParts();
        }
        if (ok) {
            if (manage && changed) MessageBox.Show(this,"设置已保存。如有安装或修复，请重新启动软件。",Text);
            DialogResult=DialogResult.OK;
        }
    }
}
