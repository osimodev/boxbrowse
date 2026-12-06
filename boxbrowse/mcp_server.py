"""Minimal MCP (stdio, JSON-RPC 2.0) wrapper. Forwards tool calls to a running boxbrowse session daemon.
Configure the session with BOXBROWSE_SESSION (default 'default'); start the daemon first with `boxbrowse start ...`."""
import json, os, shlex, sys
from .client import send
from .core import parse_tokens

SESSION = os.environ.get("BOXBROWSE_SESSION", "default")

TOOLS = [
    {"name": "browse", "description": "Run one boxbrowse command, written exactly like the CLI, e.g. 'open example.com', 'snap', "
     "'click 12', 'click @Search', 'type 4 \"Casey\" --enter', 'read', 'find \"Order\"'. Returns a compact text page view. "
     "Hard-stop words (pay, buy, refund, delete, log out...) are refused unless --confirm is added with the owner's approval.",
     "inputSchema": {"type": "object", "properties": {"command": {"type": "string"}}, "required": ["command"]}},
    {"name": "browse_action", "description": "Run one boxbrowse action as structured JSON {cmd, args, opts}.",
     "inputSchema": {"type": "object", "properties": {"cmd": {"type": "string"}, "args": {"type": "array", "items": {"type": "string"}},
                     "opts": {"type": "object"}}, "required": ["cmd"]}},
]

def handle(msg):
    m, mid = msg.get("method"), msg.get("id")
    if m == "initialize":
        return {"protocolVersion": msg.get("params", {}).get("protocolVersion", "2024-11-05"),
                "capabilities": {"tools": {}}, "serverInfo": {"name": "boxbrowse", "version": "0.1.0"}}
    if m == "tools/list":
        return {"tools": TOOLS}
    if m == "tools/call":
        p = msg.get("params", {}); a = p.get("arguments", {}) or {}
        act = parse_tokens(shlex.split(a["command"])) if p.get("name") == "browse" else \
            {"cmd": a.get("cmd"), "args": a.get("args", []), "opts": a.get("opts", {})}
        try:
            r = send(act, SESSION)
        except SystemExit as e:
            return {"content": [{"type": "text", "text": str(e)}], "isError": True}
        return {"content": [{"type": "text", "text": r.get("text") or r.get("error", "")}], "isError": not r.get("ok")}
    if m == "ping":
        return {}
    return None

def main():
    for line in sys.stdin:
        try:
            msg = json.loads(line)
        except Exception:
            continue
        if "id" not in msg:
            continue  # notification
        res = handle(msg)
        out = {"jsonrpc": "2.0", "id": msg["id"]}
        if res is None:
            out["error"] = {"code": -32601, "message": "method not found"}
        else:
            out["result"] = res
        sys.stdout.write(json.dumps(out) + "\n"); sys.stdout.flush()

if __name__ == "__main__":
    main()
