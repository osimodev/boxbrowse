"""Command timing: every command's ms is appended to timing.jsonl; `timer start LABEL` / `timer stop` mark a run."""
import json, time
from .config import timing_path

def log(rec):
    try:
        with open(timing_path(), "a") as f:
            f.write(json.dumps(rec) + "\n")
    except Exception:
        pass

def _read():
    p = timing_path()
    if not p.exists():
        return []
    out = []
    for l in p.read_text().splitlines():
        try:
            out.append(json.loads(l))
        except Exception:
            pass
    return out

def _fmt(ms):
    return f"{ms / 1000:.1f}s" if ms >= 1000 else f"{int(ms)}ms"

def report(label=None, last=None):
    """Per-step and total times for a timer run (latest, or LABEL; several runs with the same label are listed newest first)."""
    recs = _read()
    runs = [r for r in recs if r.get("type") == "timer"]
    steps = [r for r in recs if r.get("type") == "step"]
    if last:
        sel = steps[-int(last):]
        tot = sum(s["ms"] for s in sel)
        txt = [f"last {len(sel)} commands:"] + [f'  {i+1:2d}. {s["ms"]:6d} ms  {s["cmd"]} {s.get("args","")}' for i, s in enumerate(sel)] + [f"  total command time: {_fmt(tot)}"]
        return "\n".join(txt), {"steps": sel, "command_ms": tot}
    cand = [r for r in runs if (label is None or r["run"] == label)]
    if not cand:
        open_ = [s for s in steps if s.get("run") and (label is None or s["run"] == label)]
        if not open_:
            return "no timer runs yet (boxbrowse timer start LABEL ... timer stop)", {}
        lab = open_[-1]["run"]
        sid = open_[-1]["sid"]
        run = {"run": lab, "sid": sid, "t0": min(s["ts"] - s["ms"] / 1000 for s in open_ if s["run"] == lab and s["sid"] == sid), "t1": None}
    else:
        run = cand[-1]
    sel = [s for s in steps if s.get("run") == run["run"] and s.get("sid") == run["sid"] and s.get("run_t0") == run.get("t0")]
    if not sel:
        sel = [s for s in steps if s.get("run") == run["run"] and s.get("sid") == run["sid"]]
    cmd_ms = sum(s["ms"] for s in sel)
    t1 = run.get("t1") or (sel[-1]["ts"] if sel else run["t0"])
    wall = max(0.0, (t1 - run["t0"]) * 1000)
    idle = max(0.0, wall - cmd_ms)
    lines = [f'run "{run["run"]}" ({time.strftime("%H:%M:%S", time.localtime(run["t0"]))}{"" if run.get("t1") else ", still running"}):']
    prev = run["t0"]
    for i, s in enumerate(sel, 1):
        gap = max(0.0, (s["ts"] - s["ms"] / 1000 - prev) * 1000)
        prev = s["ts"]
        flag = "" if s.get("ok", True) else ("  (hard stop)" if s.get("hardstop") else "  (failed)")
        lines.append(f'  {i:2d}. {_fmt(s["ms"]):>7}  {s["cmd"]} {s.get("args","")}{flag}   [+{_fmt(gap)} before]')
    by = {}
    for s in sel:
        by[s["cmd"]] = by.get(s["cmd"], 0) + s["ms"]
    lines.append(f'  commands: {len(sel)}   command time: {_fmt(cmd_ms)}   wall clock: {_fmt(wall)}   waiting between commands (bot/model thinking): {_fmt(idle)}')
    lines.append("  by command: " + ", ".join(f"{k} {_fmt(v)}" for k, v in sorted(by.items(), key=lambda kv: -kv[1])))
    slow = sorted(sel, key=lambda s: -s["ms"])[:3]
    lines.append("  slowest: " + "; ".join(f'{s["cmd"]} {s.get("args","")} {_fmt(s["ms"])}' for s in slow))
    data = {"run": run["run"], "steps": sel, "command_ms": cmd_ms, "wall_ms": wall, "idle_ms": idle}
    return "\n".join(lines), data
