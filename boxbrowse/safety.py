"""Hard-stop list: clicks/typing on elements whose label matches these words are refused without --confirm."""
import os, re
from .config import hardstop_path

DEFAULT_WORDS = [
    "pay", "pay now", "purchase", "buy", "buy now", "buy postage", "checkout", "check out", "place order",
    "confirm order", "submit order", "complete order", "confirm and pay", "refund", "issue refund",
    "delete", "remove listing", "cancel order", "deactivate", "close account",
    "log out", "logout", "log off", "sign out", "signout", "switch account",
    "send", "send message", "send reply", "publish",
]

def load_words():
    env = os.environ.get("BOXBROWSE_HARDSTOP")
    if env:
        return [w.strip() for w in env.split(",") if w.strip()]
    p = hardstop_path()
    if not p.exists():
        p.write_text("# boxbrowse hard-stop words: one per line, case-insensitive, whole-word match.\n"
                     "# A click/type/select/check/press-Enter on an element whose label matches needs --confirm.\n"
                     + "\n".join(DEFAULT_WORDS) + "\n")
    return [l.strip() for l in p.read_text().splitlines() if l.strip() and not l.startswith("#")]

_cache = {"mtime": None, "rx": None}

def pattern():
    p = hardstop_path()
    words = load_words()
    m = (p.stat().st_mtime if p.exists() else 0, os.environ.get("BOXBROWSE_HARDSTOP"))
    if _cache["mtime"] != m:
        alts = "|".join(r"\s+".join(map(re.escape, w.split())) for w in sorted(words, key=len, reverse=True))
        _cache["rx"] = re.compile(r"(?<![a-z0-9])(" + alts + r")(?![a-z0-9])", re.I) if alts else None
        _cache["mtime"] = m
    return _cache["rx"]

def check(*texts):
    """Return the matched hard-stop word, or None."""
    rx = pattern()
    if not rx:
        return None
    for t in texts:
        if t:
            m = rx.search(str(t))
            if m:
                return m.group(1)
    return None
