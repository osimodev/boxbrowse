import json, socket
from .config import sock_path

def send(action, session="default", timeout=330):
    sp = sock_path(session)
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(str(sp))
    except (FileNotFoundError, ConnectionRefusedError):
        raise SystemExit(f"boxbrowse: no running session '{session}'. Start one: boxbrowse start --launch --user-data-dir DIR  (or --cdp http://127.0.0.1:PORT)")
    with s, s.makefile("rwb") as f:
        f.write((json.dumps(action) + "\n").encode()); f.flush()
        line = f.readline()
        if not line.strip():
            if action.get("cmd") in ("close", "stop"):
                return {"ok": True, "cmd": action.get("cmd"), "text": "closed"}   # the daemon exits as it closes
            return {"ok": False, "error": "the session closed the connection without answering (it may have exited); run `boxbrowse status`"}
        return json.loads(line)
