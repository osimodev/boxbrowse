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
        vs, rest = parse_vars(argv[2:])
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
            r = send(act, session)
            if as_json:
                print(json.dumps(r, default=str))
            else:
                print(f"$ {ln}  ({r.get('ms')} ms)\n{r.get('text') or 'ERROR: ' + r.get('error', '')}\n")
            if not r.get("ok"):
                rc = 3 if r.get("hardstop") else 1
                if not act["opts"].get("keep_going"):
                    break
        return rc
    act = parse_tokens(argv)
    r = send(act, session)
    if as_json:
        print(json.dumps(r, default=str))
    else:
        print(r.get("text") if r.get("ok") else "ERROR: " + r.get("error", ""))
        if r.get("ok") and act["cmd"] not in ("open", "snap", "tabs", "read", "find", "top", "help", "status", "eval", "downloads", "close") and False:
            pass
    return 0 if r.get("ok") else (3 if r.get("hardstop") else 1)

if __name__ == "__main__":
    sys.exit(main())
