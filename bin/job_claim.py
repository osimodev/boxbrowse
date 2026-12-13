#!/usr/bin/env python3
"""job_claim.py: per-job claim + send-ledger CLI for the duplicate-send guard (boxbrowse/sendguard.py).

  job_claim.py take    <job> --run <id> [--ttl 1800] [--pid N] [--strict-pid] [--note TEXT]   exit 0 got/renewed it, 10 another live run holds it
  job_claim.py check   <job> [--run <id>]                                                      exit 0 free/yours/expired (go ahead), 10 held by ANOTHER live run (skip the job)
  job_claim.py release <job> --run <id> [--force]                                              exit 0
  job_claim.py ledger  <job>                                                                   show <jobs_dir>/<job>/sent_messages.jsonl
  job_claim.py void    <job> --index N --reason TEXT                                           mark ledger line N as voided (a send that did NOT really go out) so it can be resent

Claim file: <jobs_dir>/<job>/CLAIM (JSON: run, pid, host, taken_iso, ttl, expires_at). Created atomically (tmp file + os.link); TTL default 30 min, a stale claim
is taken over automatically. Every guarded send renews the TTL. Add --json for machine output.
"""
import argparse, json, os, sys, time
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from boxbrowse import sendguard as sg

def out(args, obj, text):
    print(json.dumps(obj, default=str) if args.json else text)

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=["take", "check", "release", "ledger", "void"])
    ap.add_argument("job")
    ap.add_argument("--run"); ap.add_argument("--ttl", type=int); ap.add_argument("--pid", type=int)
    ap.add_argument("--strict-pid", action="store_true", help="treat the claim as stale as soon as --pid is dead")
    ap.add_argument("--note", default=""); ap.add_argument("--force", action="store_true")
    ap.add_argument("--index", type=int); ap.add_argument("--reason", default=""); ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    job = a.job.lstrip("#")
    run = a.run or os.environ.get("SENDGUARD_RUN") or os.environ.get("BOXBROWSE_RUN")
    try:
        if a.action == "take":
            if not run:
                out(a, {"ok": False, "error": "--run <id> is required"}, "ERROR: --run <id> is required"); return 2
            ok, st = sg.claim_take(job, run, a.ttl, a.pid, a.note, a.strict_pid)
            c = st.get("claim") or {}
            if ok:
                out(a, {"ok": True, "job": job, **st}, f"CLAIM OK {job}: {st.get('action')} by run '{run}', expires in {st['seconds_left']//60} min ({sg.job_path(job)}/CLAIM)")
                return 0
            out(a, {"ok": False, "job": job, **st}, f"CLAIM HELD {job}: run '{c.get('run')}' has it ({st['seconds_left']//60} min left, taken {c.get('taken_iso')}). Skip this job.")
            return sg.EXIT_HELD
        if a.action == "check":
            st = sg.claim_status(job, run); c = st.get("claim") or {}
            word = {"free": "FREE", "mine": "MINE", "other": "HELD", "expired": "EXPIRED"}[st["state"]]
            msg = f"{word} {job}" + (f": run '{c.get('run')}', {st['seconds_left']//60} min left" if st["state"] in ("mine", "other") else (f" (stale claim of run '{c.get('run')}' can be taken over)" if st["state"] == "expired" else ""))
            out(a, {"ok": st["state"] != "other", "job": job, **st}, msg)
            return sg.EXIT_HELD if st["state"] == "other" else 0
        if a.action == "release":
            if not run and not a.force:
                out(a, {"ok": False, "error": "--run <id> is required"}, "ERROR: --run <id> is required"); return 2
            ok, msg = sg.claim_release(job, run or "", a.force)
            out(a, {"ok": ok, "message": msg}, ("RELEASED " if ok else "REFUSED ") + f"{job}: {msg}")
            return 0 if ok else sg.EXIT_HELD
        if a.action == "ledger":
            rows = sg.ledger_read(job)
            if a.json:
                print(json.dumps(rows, ensure_ascii=False)); return 0
            if not rows:
                print(f"{job}: no messages logged"); return 0
            for i, e in enumerate(rows):
                print(f"[{i}] {e.get('iso')} {e.get('status'):<18} step={e.get('step') or '-':<10} run={e.get('run') or '-':<14} img={(e.get('image_name') or '-')} {(e.get('image_sha256') or '')[:10]}  text={e.get('text','')[:70]!r}")
            return 0
        if a.action == "void":
            if a.index is None or not a.reason:
                print("ERROR: --index N and --reason TEXT are required"); return 2
            with sg.ledger_lock(job):
                p = sg.ledger_path(job)
                lines = p.read_text().splitlines() if p.exists() else []
                if not (0 <= a.index < len(lines)):
                    print(f"ERROR: no ledger line {a.index} (have {len(lines)})"); return 2
                e = json.loads(lines[a.index]); e["status"] = "voided"; e["void_reason"] = a.reason; e["void_iso"] = sg.now_iso()
                lines[a.index] = json.dumps(e, ensure_ascii=False)
                tmp = str(p) + ".tmp"; Path(tmp).write_text("\n".join(lines) + "\n"); os.replace(tmp, p)
            print(f"VOIDED ledger line {a.index} of {job}: {a.reason}"); return 0
    except sg.Block as b:
        out(a, {"ok": False, "error": b.msg}, "ERROR: " + b.msg); return sg.EXIT_BLOCK
    except ValueError as e:
        print("ERROR:", e); return 2

if __name__ == "__main__":
    sys.exit(main())
