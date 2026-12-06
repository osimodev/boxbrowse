"""Per-site usage memory: which elements an agent actually uses on each page pattern."""
import json, os, re, time, tempfile
from urllib.parse import urlparse
from .config import usage_path

HALF_LIFE_DAYS = float(os.environ.get("BOXBROWSE_HALF_LIFE_DAYS", "14"))
STAR_SCORE = float(os.environ.get("BOXBROWSE_STAR_SCORE", "2"))

def page_key(url: str) -> str:
    u = urlparse(url or "")
    host = (u.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    segs = []
    for s in (u.path or "/").split("/"):
        if not s:
            continue
        if re.search(r"\d", s) and (re.fullmatch(r"[\d,.-]+", s) or len(re.sub(r"\D", "", s)) >= 3):
            s = ":n"
        elif len(s) > 30 or s.count("-") >= 3:
            s = ":slug"
        segs.append(s)
    return host + "/" + "/".join(segs)

def signature(item) -> str:
    # long digit runs (order numbers, tracking numbers, ids) are normalised so "#1000000001" and "#1000000002" learn as one element
    name = re.sub(r"\d{4,}", "#", item["name"].lower())
    key = re.sub(r"\d{4,}", "#", item.get("key", ""))
    return f'{item["role"]}|{name}|{key}'

class Usage:
    def __init__(self, path=None):
        self.path = path or usage_path()
        self.data = {}
        self._mtime = None
        self.reload()

    def reload(self):
        try:
            m = os.path.getmtime(self.path)
            if m != self._mtime:
                self.data = json.loads(open(self.path).read() or "{}")
                self._mtime = m
        except FileNotFoundError:
            self.data = {}
        except Exception:
            self.data = {}

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self.path.parent), suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump(self.data, f, indent=1)
        os.replace(tmp, self.path)
        self._mtime = os.path.getmtime(self.path)

    def bump(self, url, item, action):
        self.reload()
        pk = page_key(url)
        sig = signature(item)
        e = self.data.setdefault(pk, {}).setdefault(sig, {"n": 0, "role": item["role"], "name": item["name"], "actions": {}})
        e["n"] += 1
        e["last"] = time.time()
        e["actions"][action] = e["actions"].get(action, 0) + 1
        self.save()

    def log_peek(self, url, reason):
        """Record that a bot needed eyes on this page pattern, so text coverage can be improved later."""
        self.reload()
        e = self.data.setdefault("__peeks__", {}).setdefault(page_key(url), {"n": 0, "reasons": {}})
        e["n"] += 1
        e["last"] = time.time()
        e["reasons"][reason[:80]] = e["reasons"].get(reason[:80], 0) + 1
        self.save()

    @staticmethod
    def score(e, now=None):
        now = now or time.time()
        age_days = max(0.0, (now - e.get("last", now)) / 86400)
        return e.get("n", 0) * (0.5 ** (age_days / HALF_LIFE_DAYS))

    def scores_for(self, url):
        self.reload()
        now = time.time()
        return {sig: self.score(e, now) for sig, e in self.data.get(page_key(url), {}).items()}

    def top(self, url, k=15):
        self.reload()
        now = time.time()
        ents = self.data.get(page_key(url), {})
        rows = sorted(((self.score(e, now), sig, e) for sig, e in ents.items()), key=lambda r: -r[0])
        return rows[:k]
