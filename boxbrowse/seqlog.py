"""Action-sequence log: what a bot did on each site, abstracted so repeated runs look the same.

One JSON line per (session, site) segment in sequences.jsonl:
  {"sid","site","t0","steps":[{"cmd","key","label","ms","hardstop"?,"confirm"?,"url"?}]}
Typed values are NEVER stored (only a variable name like $type_your_reply). Long numbers (order numbers, tracking
numbers) become $num1, $num2...; dates become $date. Site packs can add regex abstractions (names -> $name)."""
import json, re, time, uuid
from urllib.parse import urlparse
from .config import sequences_path

LOGGED = {"open", "click", "type", "select", "check", "upload", "press", "drag", "hover", "dialog", "read", "find", "back", "reload"}
DATE_RX = re.compile(r"\b\d{1,2} (?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*,? \d{4}\b|\b(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,? \d{1,2} [A-Z][a-z]{2}\b|\b\d{4}-\d{2}-\d{2}\b")
NUM_RX = re.compile(r"\d{4,}")

def slug(s):
    return re.sub(r"[^a-z0-9]+", "_", (s or "").lower()).strip("_")[:30] or "value"

class Abstractor:
    """Per-segment: maps real numbers to stable $numK variables so the same order number reuses the same variable."""
    def __init__(self, rules=None):
        self.nums = {}
        self.rules = rules or []

    def text(self, s, numbered=True):
        if not s:
            return s
        s = DATE_RX.sub("$date", s)
        for rx, to in self.rules:
            s = rx.sub(to, s)
        def num(m):
            v = m.group(0)
            if not numbered:
                return "$num"
            return "$num%d" % self.nums.setdefault(v, len(self.nums) + 1)
        return NUM_RX.sub(num, s)

    def url(self, u):
        p = urlparse(u or "")
        if not p.scheme:
            return u
        # host and port are kept literally; only the path and query are abstracted
        rest = p.path + (("?" + p.query) if p.query else "")
        return f"{p.scheme}://{p.netloc}" + self.text(rest)

def generic_key(label):
    """Step key without numbering: $num1/$num2 -> $num so runs align."""
    return re.sub(r"\$num\d+", "$num", label)

class SeqLogger:
    def __init__(self, rules_for=None):
        self.sid = uuid.uuid4().hex[:10]
        self.seg = None
        self.rules_for = rules_for or (lambda site: [])
        self.disabled = False

    def _site(self, url):
        h = (urlparse(url or "").hostname or "").lower()
        return h[4:] if h.startswith("www.") else h

    def _flush(self):
        if self.seg and self.seg["steps"] and not self.disabled:
            try:
                with open(sequences_path(), "a") as f:
                    f.write(json.dumps({k: v for k, v in self.seg.items() if k != "abs"}) + "\n")
            except Exception:
                pass
        self.seg = None

    def record(self, step, url):
        """step: {cmd, text, ms, ...}; url: page URL at the time of the action."""
        site = self._site(url) or "local"
        if step["cmd"] == "open":
            site = self._site(step.get("url_raw") or url) or site
        if self.seg is None or self.seg["site"] != site:
            self._flush()
            self.seg = {"sid": self.sid, "site": site, "t0": time.time(), "steps": [], "abs": Abstractor(self.rules_for(site))}
        a = self.seg["abs"]
        cmd = step["cmd"]
        d = {"cmd": cmd, "ms": step.get("ms", 0)}
        if cmd == "open":
            lab = a.url(step.get("url_raw", ""))
        elif cmd in ("click", "hover", "check", "upload", "select", "drag"):
            role, name = step.get("role", ""), a.text(step.get("name", ""))
            lab = f'{role} "{name}"'
            if cmd == "select":
                lab += f' = "{a.text(step.get("value", ""))}"'
            if cmd == "check" and step.get("off"):
                lab += " off"
            if cmd == "upload":
                d["var"] = "$file"
        elif cmd == "type":
            var = "$" + slug(step.get("name"))
            lab = f'{step.get("role","")} "{a.text(step.get("name",""))}" <- {var}'
            d["var"] = var
            d["len"] = step.get("len", 0)
            if step.get("enter"):
                lab += " +enter"
                d["enter"] = True
        elif cmd == "press":
            lab = step.get("key", "")
        elif cmd == "dialog":
            lab = step.get("text", "")
        else:
            lab = step.get("text", "")
        d["label"] = f"{cmd} {lab}".strip()
        d["key"] = generic_key(d["label"])
        d["page"] = step.get("page", "")
        if step.get("name"):
            d["name"] = a.text(step["name"])
        if cmd in ("click", "hover", "check", "select", "type", "upload", "drag"):
            d["role"] = step.get("role", "")
        if cmd == "select":
            d["value"] = a.text(step.get("value", ""))
        if step.get("hardstop"):
            d["hardstop"] = True
        if step.get("confirm"):
            d["confirm"] = True
        if step.get("dup"):
            d["dup"] = step["dup"]
        self.seg["steps"].append(d)

    def end_segment(self):
        self._flush()
