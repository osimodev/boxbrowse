"""boxbrowse CLI.  boxbrowse start --launch --user-data-dir DIR | --cdp URL ;  boxbrowse <cmd> ...  ;  boxbrowse stop"""
import json, os, shlex, subprocess, sys, time
from .config import sock_path, run_dir
from .core import parse_tokens
from .client import send

LOCAL_CMDS = {"habits", "macro", "pack", "timing"}
START_FLAGS = {"--launch": 0, "--headed": 0, "--user-data-dir": 1, "--cdp": 1, "--chrome": 1, "--proxy": 1, "--http-port": 1, "--http-host": 1}

def _session(argv):
    if "--session" in argv:
        i = argv.index("--session"); s = argv[i + 1]; del argv[i:i + 2]; return s
    return os.environ.get("BOXBROWSE_SESSION", "default")

def start(argv, session):
    sp = sock_path(session)
    if sp.exists():
        try:
            send({"cmd": "status"}, session, timeout=5)
            print(f"session '{session}' already running"); return 0
        except SystemExit:
            pass
        except Exception:
            sp.unlink()
    log = open(run_dir() / f"{session}.log", "w")
    p = subprocess.Popen([sys.executable, "-m", "boxbrowse.server", "--session", session] + argv,
                         stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    logp = run_dir() / f"{session}.log"
    for _ in range(300):
        time.sleep(0.1)
        if sp.exists() and "READY" in logp.read_text():
            print(f"session '{session}' started (pid {p.pid})"); return 0
        if p.poll() is not None:
            break
    print("failed to start:\n" + (run_dir() / f"{session}.log").read_text()[-2000:], file=sys.stderr)
    return 1

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    session = _session(argv)
    as_json = "--json" in argv
    if as_json:
        argv.remove("--json")
    if not argv or argv[0] in ("-h", "--help"):
        print(__doc__); argv = ["help"]
    if argv[0] == "start":
        return start(argv[1:], session)
    if argv[0] == "stop":
        argv[0] = "close"
    if argv[0] in LOCAL_CMDS:
        # file-only commands: no running browser needed
        from . import habits as H
        act = parse_tokens(argv)
        try:
            if act["cmd"] == "habits":
                out = H.habits(act["args"][0] if act["args"] else act["opts"].get("site"))
            elif act["cmd"] == "macro":
                out = H.macro_cmd(act["args"], act["opts"])
            elif act["cmd"] == "pack":
                out = H.pack_cmd(act["args"], act["opts"])
            else:
                out = H.timing_cmd(act["args"], act["opts"])
        except (ValueError, FileNotFoundError) as e:
            print("ERROR: " + str(e)); return 1
        print(json.dumps({"ok": True, "cmd": act["cmd"], "text": out[0], "data": out[1]}, default=str) if as_json else out[0])
        return 0
    if argv[0] == "run" and len(argv) > 1:
        # run a flow (file path, or NAME in the flows dir) client-side so each step prints as it goes; stops at first failure.
        # extra name=value args fill $vars in the flow.
        from .habits import load_flow, parse_vars
        rest_args, until = [], None
        it = iter(argv[2:])
        for t in it:                                   # --until TEXT: dry-run, stop BEFORE the first step containing TEXT
            if t == "--until":
                until = next(it, None)
            else:
                rest_args.append(t)
        vs, rest = parse_vars(rest_args)
        extra = parse_tokens(rest or ["x"])["opts"]
        try:
            acts, warns = load_flow(argv[1], vs)
        except (ValueError, FileNotFoundError) as e:
            print("ERROR: " + str(e)); return 1
        for w in warns:
            print(w, file=sys.stderr)
        if extra.get("confirm"):
            print("WARNING: run --confirm applies --confirm to EVERY step: hard stops are bypassed for the whole flow.", file=sys.stderr)
        rc = 0
        for act in acts:
            act["opts"].update(extra)
            ln = " ".join([act["cmd"]] + [shlex.quote(x) for x in act["args"]])
            if until and until.lower() in ln.lower():
                print(f"(dry-run: stopped BEFORE the step: {ln})")
                break
            r = guarded_send(act, session)
            if as_json:
                print(json.dumps(r, default=str))
            else:
                print(f"$ {ln}  ({r.get('ms')} ms)\n{r.get('text') or 'ERROR: ' + r.get('error', '')}\n")
            if not r.get("ok"):
                rc = 5 if r.get("sendguard") else (3 if r.get("hardstop") else 1)
                if not act["opts"].get("keep_going"):
                    break
        return rc
    act = parse_tokens(argv)
    r = guarded_send(act, session)
    if as_json:
        print(json.dumps(r, default=str))
    else:
        print(r.get("text") if r.get("ok") else "ERROR: " + r.get("error", ""))
        if r.get("ok") and act["cmd"] not in ("open", "snap", "tabs", "read", "find", "top", "help", "status", "eval", "downloads", "close") and False:
            pass
    return 0 if r.get("ok") else (5 if r.get("sendguard") else (3 if r.get("hardstop") else 1))

# ---------- sendguard: every confirmed "Send" click that has a draft in a compose box is checked and ledgered; see boxbrowse/sendguard.py ----------
def guarded_send(act, session):
    """Drop-in for send(): same return value. Adds the job claim / send ledger / pre-send thread check around a 'click <Send> --confirm'
    that has a draft in the compose box, and records uploads (file hashes). Internal errors fail open (warning); only a deliberate block stops a send."""
    try:
        from . import sendguard as sg
    except Exception as e:                                       # never let a guard import problem break normal work
        print(f"SENDGUARD internal error (not blocking): {e}", file=sys.stderr)
        return send(act, session)
    opts = act.get("opts", {})
    cmd = act.get("cmd")
    try:
        cfg = sg.load_config()
        if not cfg.get("enabled", True):
            return send(act, session)
        if cmd == "click" and opts.get("confirm"):
            ref = " ".join(str(a) for a in act.get("args", []))
            ev = lambda js: _sg_eval(js, session)
            info0 = ev(sg.info_js(ref, thread=False, cfg=cfg))
            if sg.is_send_target(info0, cfg):
                ctx = sg.Ctx(opts.get("job"), opts.get("run"), opts.get("step"), opts.get("allow_repeat"), session=session, source="cli")
                act["opts"] = dict(opts, sg_checked=True)         # tell a (restarted) daemon the guard already ran
                sent = {}
                def _do():
                    sent["res"] = send(act, session)
                    return sent["res"]
                try:
                    return sg.guard_send(ctx, ref, ev, _do, lambda r: bool(r.get("ok")), info0=info0)
                except sg.Block as b:
                    return {"ok": False, "sendguard": True, "code": b.code, "error": f"SENDGUARD BLOCKED ({b.code}): {b.msg}", "cmd": "click", "ms": 0}
    except SystemExit:
        raise
    except Exception as e:
        if "sent" in locals() and sent.get("res") is not None:      # the click already happened: never send it a second time
            print(f"SENDGUARD internal error after the click (not re-sending): {type(e).__name__}: {e}", file=sys.stderr)
            return sent["res"]
        try:
            sg.log_error(f"guarded_send failed open: {type(e).__name__}: {e}")
        except Exception:
            pass
        print(f"SENDGUARD internal error (not blocking): {type(e).__name__}: {e}", file=sys.stderr)
        if act.get("opts", {}).get("sg_checked"):
            act["opts"] = {k: v for k, v in act["opts"].items() if k != "sg_checked"}
    r = send(act, session)
    if cmd == "upload" and r.get("ok") and len(act.get("args", [])) > 1:
        try:
            from . import sendguard as sg
            for f in act["args"][1:]:
                sg.note_attach(session, opts.get("job") or sg.job_from_url(r.get("url")), str(f).strip().strip("\"'"))
        except Exception:
            pass
    return r

def _sg_eval(js, session):
    r = send({"cmd": "eval", "args": [js], "opts": {}}, session)
    if not r.get("ok"):
        raise RuntimeError("eval failed: " + str(r.get("error"))[:200])
    return (r.get("data") or {}).get("result")

if __name__ == "__main__":
    sys.exit(main())
