"""Site packs: sites/<domain>.yaml pins or hides elements and names fields for `read --fields`.

domain: etsy.com
mode: full            # full | learned | auto  (default view for `snap` on this site)
pin:  ["Get postage labels", "re:^#\\d{4,}$"]     # always shown in learned/auto views (and starred)
hide: ["re:^unlabeled "]                          # never shown in learned/auto views
pages:                                            # optional per-page overrides, glob on the URL path
  - match: "/your/orders/*"
    pin: ["Message"]
fields:                                           # for `read --fields`
  personalisation: {after: "Personalization:", until_blank: true}
  ship_to:         {line: "Delivery to", lines: 5}
  order_number:    {regex: 'Receipt #(\\d+)'}
abstract:                                          # regex -> replacement used by the habit logger
  - {re: '^Order from .+', to: 'Order from $name'}
"""
import fnmatch, os, re
from urllib.parse import urlparse
from .config import sites_dir

_cache = {}

def _yaml():
    try:
        import yaml
        return yaml
    except ImportError:
        return None

def host_of(url):
    h = (urlparse(url or "").hostname or "").lower()
    return h[4:] if h.startswith("www.") else h

def load_pack(url_or_host):
    """Return the pack dict for a URL/host (matching domain or parent domain), or None."""
    host = host_of(url_or_host) if "/" in url_or_host or ":" in url_or_host else url_or_host.lower()
    if not host:
        return None
    parts = host.split(".")
    for i in range(max(1, len(parts) - 1)):
        dom = ".".join(parts[i:])
        for ext in (".yaml", ".yml"):
            p = sites_dir() / (dom + ext)
            if p.exists():
                m = p.stat().st_mtime
                c = _cache.get(str(p))
                if c and c[0] == m:
                    return c[1]
                y = _yaml()
                if y is None:
                    return None
                try:
                    d = y.safe_load(p.read_text()) or {}
                except Exception:
                    d = {}
                d.setdefault("domain", dom)
                d["_path"] = str(p)
                _cache[str(p)] = (m, d)
                return d
    return None

def matcher(patterns):
    """Compile 'text' (case-insensitive substring) or 're:regex' patterns into one predicate on a label."""
    subs, rxs = [], []
    for p in patterns or []:
        p = str(p)
        if p.startswith("re:"):
            try:
                rxs.append(re.compile(p[3:], re.I))
            except re.error:
                pass
        else:
            subs.append(p.lower())
    def f(label):
        l = (label or "").lower()
        return any(s in l for s in subs) or any(r.search(label or "") for r in rxs)
    return f

def view_rules(pack, url):
    """(pin_fn, hide_fn) for this URL, merging top-level and matching page-section rules."""
    if not pack:
        return (lambda l: False), (lambda l: False)
    pin, hide = list(pack.get("pin") or []), list(pack.get("hide") or [])
    path = urlparse(url or "").path or "/"
    for sec in pack.get("pages") or []:
        if fnmatch.fnmatch(path, str(sec.get("match", "*"))):
            pin += sec.get("pin") or []
            hide += sec.get("hide") or []
    return matcher(pin), matcher(hide)

def abstract_rules(host):
    pack = load_pack(host)
    out = []
    for r in (pack or {}).get("abstract") or []:
        try:
            out.append((re.compile(r["re"]), r["to"]))
        except Exception:
            pass
    return out

def extract_fields(pack, text):
    """Apply the pack's field definitions to text; returns {name: value or None}."""
    lines = text.splitlines()
    out = {}
    for name, spec in ((pack or {}).get("fields") or {}).items():
        spec = spec or {}
        val = None
        if "regex" in spec:
            m = re.search(spec["regex"], text, re.M)
            if m:
                val = (m.group(1) if m.groups() else m.group(0)).strip()
        elif "line" in spec:
            want = str(spec["line"]).strip().lower()
            for i, l in enumerate(lines):
                if l.strip().lower() == want:
                    j = i + 1
                    while j < len(lines) and not lines[j].strip():
                        j += 1
                    got = []
                    until_blank = spec.get("until_blank", True)
                    while j < len(lines) and len(got) < int(spec.get("lines", 1)):
                        if not lines[j].strip():
                            if until_blank:
                                break
                            j += 1
                            continue
                        got.append(lines[j].strip())
                        j += 1
                    if got:
                        val = "\n".join(got)
                        break
        elif "after" in spec:
            a = str(spec["after"])
            for i, l in enumerate(lines):
                k = l.find(a)
                if k >= 0:
                    first = l[k + len(a):].strip()
                    got = [first] if first else []
                    if spec.get("until_blank"):
                        j = i + 1
                        while j < len(lines) and lines[j].strip() and len(got) < int(spec.get("lines", 8)):
                            got.append(lines[j].strip()); j += 1
                    if got:
                        val = "\n".join(got)
                        break
        out[name] = val
    return out

def fmt_fields(fields):
    rows = []
    for k, v in fields.items():
        if v is None:
            rows.append(f"{k}: (not found)")
        else:
            ls = v.split("\n")
            rows.append(f"{k}: {ls[0]}" + "".join("\n  " + x for x in ls[1:]))
    return "\n".join(rows)

NOISE_HIDE = ["re:^unlabeled ", "re:^link to "]

def name_to_pattern(name):
    """Turn a learned element label into a pin pattern (long numbers become regex digits)."""
    if re.search(r"\d{4,}", name):
        return "re:^" + re.sub(r"\\\d\{4,\}|\d{4,}", lambda m: r"\d{4,}", re.escape(name)) + "$"
    return name

def init_pack(domain, usage_data, seed=None, mode="full"):
    """Build a starter pack dict from usage.json data (+ optional seed pins/fields)."""
    pins = []
    for pk, ents in (usage_data or {}).items():
        if pk.startswith("__") or not pk.lower().startswith(domain.lower()):
            continue
        for sig, e in ents.items():
            if e.get("n", 0) >= 1 and not e["name"].lower().startswith("unlabeled"):
                p = name_to_pattern(e["name"])
                if p not in pins:
                    pins.append(p)
    pack = {"domain": domain, "mode": mode, "pin": pins, "hide": list(NOISE_HIDE), "fields": {}, "abstract": []}
    for k, v in (seed or {}).items():
        if isinstance(v, list):
            for x in v:
                if x not in pack[k]:
                    pack[k].append(x)
        elif isinstance(v, dict):
            pack[k].update(v)
        else:
            pack[k] = v
    return pack

def write_pack(pack, path=None):
    y = _yaml()
    if y is None:
        raise RuntimeError("pyyaml is required for site packs (pip install pyyaml)")
    path = path or (sites_dir() / f"{pack['domain']}.yaml")
    body = y.safe_dump({k: v for k, v in pack.items() if not k.startswith("_")}, sort_keys=False, allow_unicode=True, width=100)
    path.write_text(f"# boxbrowse site pack for {pack['domain']} (see boxbrowse/sites.py for the format)\n" + body)
    return path
