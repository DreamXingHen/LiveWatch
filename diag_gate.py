"""diag_gate.py — 现场诊断：实时看门控分数，验证"画面变了会不会出事件"。

用法：python diag_gate.py [秒数]
会自己开一个记事本窗口再关掉，观察分数是否冲到阈值以上。
"""

from __future__ import annotations

import statistics
import subprocess
import sys
import threading
import time

from dsh_live_watch.core.gate import Gate
from dsh_live_watch.sources.capture import CaptureSource


def main() -> int:
    dur = float(sys.argv[1]) if len(sys.argv) > 1 else 5.0
    src = CaptureSource(1280, 720, 10, source="desktop", engine="ddagrab")
    gate = Gate(1280, 720)

    def burst():
        """开一个巨大的纯色窗口 3 秒——这是最确定的"画面大变化"。"""
        time.sleep(1.2)
        ps = (
            "Add-Type -AssemblyName System.Windows.Forms;"
            "$f=New-Object System.Windows.Forms.Form;"
            "$f.BackColor='Red';$f.TopMost=$true;"
            "$f.StartPosition='Manual';$f.Location=New-Object System.Drawing.Point(200,150);"
            "$f.Size=New-Object System.Drawing.Size(900,600);"
            "$f.Show();Start-Sleep -Seconds 3;$f.Close()"
        )
        p = subprocess.Popen(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
            creationflags=0x08000000,
        )
        p.wait()

    threading.Thread(target=burst, daemon=True).start()

    scores = []
    t0 = time.time()
    for frame, seq, t_rel in src.frames():
        if time.time() - t0 > dur:
            break
        r = gate.step(frame, t_rel)
        scores.append(r["score"])
        if r["score"] > 1.0 or r["verdict"] != "same":
            print("t=%5.2f score=%7.2f verdict=%-6s ratio=%s" %
                  (t_rel, r["score"], r["verdict"], r["ratio"]))
    src.stop()

    print("\n帧数=%d 中位数=%.2f 最大=%.2f" %
          (len(scores), statistics.median(scores) if scores else -1,
           max(scores) if scores else -1))
    print("门控检出事件数:", len(gate.events))
    for e in gate.events:
        print("  t=%.2f score=%.2f ratio=%s" % (e["t_rel"], e["score"], e["ratio"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
