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
                     "# Write =word (e.g. =Apply) to match only a label that is exactly that word, so \"Apply changes\" stays allowed.\n"
                     + "\n".join(DEFAULT_WORDS) + "\n")
    return [l.strip() for l in p.read_text().splitlines() if l.strip() and not l.startswith("#")]

_cache = {"mtime": None, "rx": None}

def pattern():
    p = hardstop_path()
    words = load_words()
    m = (p.stat().st_mtime if p.exists() else 0, os.environ.get("BOXBROWSE_HARDSTOP"))
    if _cache["mtime"] != m:
        # a word written "=Apply" matches only a label that is exactly that word (so "Apply changes" stays allowed)
        exact = [w[1:].strip() for w in words if w.startswith("=") and w[1:].strip()]
        loose = [w for w in words if not w.startswith("=")]
        alts = "|".join(r"\s+".join(map(re.escape, w.split())) for w in sorted(loose, key=len, reverse=True))
        ex = "|".join(r"\s+".join(map(re.escape, w.split())) for w in exact)
        parts = []
        if alts:
            parts.append(r"(?<![a-z0-9])(" + alts + r")(?![a-z0-9])")
        if ex:
            parts.append(r"^\s*(" + ex + r")\s*[.!]?\s*$")
        _cache["rx"] = re.compile("|".join(parts), re.I) if parts else None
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
                return next(g for g in m.groups() if g)
    return None
