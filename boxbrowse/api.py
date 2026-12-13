"""Small Python library for scripts and generated macros. Talks to a running boxbrowse session daemon.

    from boxbrowse.api import Browser
    bb = Browser(session="default")
    bb.open("https://example.com"); bb.click("@Learn more"); print(bb.read())
Every method returns the result text and raises BrowseError (HardStop for hard stops) on failure."""
import re, sys
from .client import send

class BrowseError(RuntimeError):
    pass

class HardStop(BrowseError):
    pass

class Browser:
    def __init__(self, session="default", quiet=False):
        self.session, self.quiet = session, quiet

    def act(self, cmd, *args, **opts):
        if opts.get("confirm"):
            print(f"WARNING: {cmd} {args} uses confirm=True: hard stops are bypassed. Only do this with the owner's approval.", file=sys.stderr)
        r = send({"cmd": cmd, "args": [str(a) for a in args], "opts": {k: v for k, v in opts.items() if v not in (None, False)}}, self.session)
        if not self.quiet:
            print(f"$ {cmd} {' '.join(map(str, args))}  ({r.get('ms')} ms)")
            print(r.get("text") or r.get("error", ""))
        if not r.get("ok"):
            if r.get("hardstop"):
                raise HardStop(r.get("error"))
            raise BrowseError(r.get("error"))
        return r.get("text", "")

    def open(self, url, **o): return self.act("open", url, **o)
    def snap(self, **o): return self.act("snap", **o)
    def click(self, ref, **o): return self.act("click", ref, **o)
    def hover(self, ref, **o): return self.act("hover", ref, **o)
    def type(self, ref, text, enter=False, **o): return self.act("type", ref, text, enter=enter, **o)
    def select(self, ref, option, **o): return self.act("select", ref, option, **o)
    def check(self, ref, off=False, **o): return self.act("check", ref, off=off, **o)
    def upload(self, ref, *paths, **o): return self.act("upload", ref, *paths, **o)
    def press(self, key, **o): return self.act("press", key, **o)
    def read(self, fields=False, **o): return self.act("read", fields=fields, **o)
    def find(self, text, **o): return self.act("find", text, **o)
    def wait(self, kind, arg="", **o): return self.act("wait", kind, arg, **o)
    def back(self): return self.act("back")
    def reload(self): return self.act("reload")
    def timer_start(self, label): return self.act("timer", "start", label)
    def timer_stop(self): return self.act("timer", "stop")

def parse_args(argv, required=(), defaults=None):
    """['--session','x','order=1'] -> ('x', {'order': '1'}); exits with a clear message if required vars are missing."""
    session, v, i = "default", dict(defaults or {}), 0
    while i < len(argv):
        a = argv[i]
        if a == "--session" and i + 1 < len(argv):
            session = argv[i + 1]; i += 2; continue
        m = re.fullmatch(r"([A-Za-z_]\w*)=(.*)", a, re.S)
        if m:
            v[m.group(1)] = m.group(2)
        i += 1
    miss = [r for r in required if r not in v]
    if miss:
        raise SystemExit("missing variables: " + ", ".join(miss) + "  (usage: name=value ...)")
    return session, v
