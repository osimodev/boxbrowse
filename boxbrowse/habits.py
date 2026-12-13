"""Repetition mining over sequences.jsonl, macro generation (flow .txt + standalone .py), flow loading with $vars."""
import json, os, re, shlex, textwrap, time
import sys
from pathlib import Path
from .config import sequences_path, flows_dir

ACTIONS = {"open", "click", "type", "select", "check", "upload", "press", "drag"}

def load_segments(site=None):
    p = sequences_path()
    segs = []
    if p.exists():
        for l in p.read_text().splitlines():
            try:
                s = json.loads(l)
            except Exception:
                continue
            if site and site.lower() not in s.get("site", "").lower():
                continue
            segs.append(s)
    return segs

def mine(segs, min_count=2, min_len=2, max_len=25):
    """Closed repeated contiguous sub-sequences (non-overlapping occurrences, within or across sessions)."""
    found = {}
    for si, s in enumerate(segs):
        keys = [st["key"] for st in s["steps"]]
        for n in range(min_len, min(max_len, len(keys)) + 1):
            for i in range(0, len(keys) - n + 1):
                g = tuple(keys[i:i + n])
                if len(set(g)) == 1:
                    continue
                found.setdefault(g, []).append((si, i))
    cand = {}
    for g, occ in found.items():
        n = len(g)
        occ.sort()
        keep, last = [], {}
        for si, i in occ:
            if i >= last.get(si, -1):
                keep.append((si, i)); last[si] = i + n
        if len(keep) >= min_count and any(k.split(" ", 1)[0] in ACTIONS for k in g):
            cand[g] = keep
    # closed: drop a pattern if a longer one contains it with the same count
    out = []
    items = sorted(cand.items(), key=lambda kv: -len(kv[0]))
    for g, occ in items:
        n = len(g)
        dominated = False
        for h, hocc in out:
            if len(h) > n and len(hocc) >= len(occ):
                if any(h[k:k + n] == g for k in range(len(h) - n + 1)):
                    dominated = True; break
        if not dominated:
            out.append((g, occ))
    res = []
    for g, occ in out:
        n = len(g)
        ms = [sum(st.get("ms", 0) for st in segs[si]["steps"][i:i + n]) for si, i in occ]
        wall = []
        for si, i in occ:
            st = segs[si]["steps"][i:i + n]
            if all("t" in x for x in st):
                wall.append(st[-1]["t"] - st[0]["t"] + st[0].get("ms", 0) / 1000)
        si0, i0 = occ[0]
        res.append({"site": segs[si0]["site"], "count": len(occ), "length": n, "keys": list(g),
                    "avg_ms": int(sum(ms) / len(ms)), "avg_wall_s": round(sum(wall) / len(wall), 1) if wall else None,
                    "steps": segs[si0]["steps"][i0:i0 + n], "sessions": len({segs[si]["sid"] for si, _ in occ})})
    res.sort(key=lambda r: (-(r["count"] * r["length"]), r["site"], r["keys"]))
    for i, r in enumerate(res, 1):
        r["n"] = i
    return res

def habits(site=None, min_count=2):
    segs = load_segments(site)
    hs = mine(segs, min_count=min_count)
    if not hs:
        return ("no repeated sequences yet" + (f" for {site}" if site else "") + " (needs the same steps in 2+ places; "
                f"{sum(len(s['steps']) for s in segs)} steps logged across {len(segs)} site-runs)"), {"habits": []}
    lines = []
    for h in hs:
        wall = f", ~{h['avg_wall_s']}s wall" if h["avg_wall_s"] is not None else ""
        lines.append(f'#{h["n"]}  {h["site"]}  x{h["count"]}  {h["length"]} steps  avg {h["avg_ms"]} ms in commands{wall}')
        for st in h["steps"]:
            tag = "  (HARD STOP)" if st.get("hardstop") else ("  (was --confirm)" if st.get("confirm") else "")
            lines.append(f'      {st["label"]}{tag}')
    return "\n".join(lines), {"habits": [{k: v for k, v in h.items() if k != "steps"} | {"steps": [s["label"] for s in h["steps"]]} for h in hs]}

# ---------- macro generation ----------
VAR_RX = re.compile(r"\$([a-z][a-z0-9_]*)")

def _name_arg(name):
    return "@" + name

def step_to_line(st):
    """One flow-file line for a logged step, plus optional comments."""
    cmd, name = st["cmd"], st.get("name", "")
    c = []
    if st.get("hardstop"):
        c.append("# HARD STOP in the original run: this step needs the owner's approval; the flow stops here unless edited on purpose")
    if st.get("confirm"):
        c.append("# the original run used --confirm for this step; it is NOT carried into the macro (add --confirm by hand only with the owner's approval)")
    if st.get("dup"):
        c.append(f'# note: {st["dup"]} elements shared this label on the page; the macro takes the best match in view, check it')
    if name.startswith("unlabeled"):
        c.append("# note: this element had no text label; edit or use `find`/numbers")
    q = lambda s: shlex.quote(s) if re.search(r"[\s\"'#$&]", s) else s
    def qq(s):  # always double-quote so $vars stay readable
        return '"' + s.replace('\\', '\\\\').replace('"', '\\"') + '"'
    if cmd == "open":
        line = "open " + st["label"].split(" ", 1)[1]
    elif cmd == "click":
        line = f'click {qq(_name_arg(name))}'
    elif cmd == "hover":
        line = f'hover {qq(_name_arg(name))}'
    elif cmd == "type":
        line = f'type {qq(_name_arg(name))} {qq(st["var"])}' + (" --enter" if st.get("enter") else "")
    elif cmd == "select":
        line = f'select {qq(_name_arg(name))} {qq(st.get("value", ""))}'
    elif cmd == "check":
        line = f'check {qq(_name_arg(name))}' + (" --off" if st["label"].endswith(" off") else "")
    elif cmd == "upload":
        line = f'upload {qq(_name_arg(name))} $file'
    elif cmd == "press":
        line = f'press {st["label"].split(" ", 1)[1]}'
    elif cmd == "read":
        line = "read --max 4000"
    elif cmd == "find":
        line = f'find {qq(st["label"].split(" ", 1)[1] if " " in st["label"] else "")}'
    elif cmd in ("back", "reload"):
        line = cmd
    elif cmd == "drag":
        line = f'# drag steps are not auto-replayed: {st["label"]}'
    else:
        line = f'# {st["label"]}'
    return c, line

def vars_in(lines):
    seen = []
    for l in lines:
        if l.lstrip().startswith("#"):
            continue
        for m in VAR_RX.findall(l):
            if m not in seen:
                seen.append(m)
    return seen

def py_str(s):
    """Python source for a string that may contain $vars (becomes an f-string over the vars dict v)."""
    if "$" not in s or not VAR_RX.search(s):
        return repr(s)
    parts, last = [], 0
    for m in VAR_RX.finditer(s):
        parts.append(s[last:m.start()].replace("{", "{{").replace("}", "}}").replace("\\", "\\\\").replace("'", "\\'"))
        parts.append('{v["%s"]}' % m.group(1))
        last = m.end()
    parts.append(s[last:].replace("{", "{{").replace("}", "}}").replace("\\", "\\\\").replace("'", "\\'"))
    return "f'" + "".join(parts) + "'"

def step_to_py(st):
    cmd, name = st["cmd"], st.get("name", "")
    notes = []
    if st.get("hardstop"):
        notes.append("# HARD STOP in the original run: boxbrowse will refuse this unless the owner approves; the script stops here")
    if st.get("confirm"):
        notes.append("# original run used confirm=True; NOT carried over. Add confirm=True by hand only with the owner's approval")
    if st.get("dup"):
        notes.append(f'# note: {st["dup"]} elements shared this label; best match in view is used')
    nm = py_str(_name_arg(name)) if name else "''"
    if cmd == "open":
        line = f'bb.open({py_str(st["label"].split(" ", 1)[1])})'
    elif cmd == "click":
        line = f"bb.click({nm})"
    elif cmd == "hover":
        line = f"bb.hover({nm})"
    elif cmd == "type":
        line = f'bb.type({nm}, {py_str(st["var"])}' + (", enter=True)" if st.get("enter") else ")")
    elif cmd == "select":
        line = f'bb.select({nm}, {py_str(st.get("value", ""))})'
    elif cmd == "check":
        line = f"bb.check({nm}" + (", off=True)" if st["label"].endswith(" off") else ")")
    elif cmd == "upload":
        line = f"bb.upload({nm}, v['file'])"
    elif cmd == "press":
        line = f'bb.press({st["label"].split(" ", 1)[1]!r})'
    elif cmd == "read":
        line = "print(bb.read())"
    elif cmd == "find":
        line = f'print(bb.find({(st["label"].split(" ", 1)[1] if " " in st["label"] else "")!r}))'
    elif cmd in ("back", "reload"):
        line = f"bb.{cmd}()"
    else:
        line = f"# {st['label']}"
    return notes, line

def macro_save(name, n, site=None, outdir=None):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name or ""):
        raise ValueError("macro name must be letters, digits, - or _")
    hs = mine(load_segments(site))
    if not 1 <= n <= len(hs):
        raise ValueError(f"no habit #{n} (there are {len(hs)}; run `habits{' ' + site if site else ''}`)")
    h = hs[n - 1]
    out = Path(outdir) if outdir else flows_dir()
    out.mkdir(parents=True, exist_ok=True)
    txt, py_body, lines = [], [], []
    stop_at = None
    for i, st in enumerate(h["steps"]):
        cm, line = step_to_line(st)
        txt += cm + [line]
        lines.append(line)
        pn, pl = step_to_py(st)
        py_body += ["    " + x for x in pn] + ["    " + pl]
        if st.get("hardstop") and stop_at is None:
            stop_at = i + 1
    names = vars_in(lines)
    head = [f"# macro {name}: generated by `boxbrowse macro save` from habit #{n} on {h['site']} ({h['count']} runs, {h['length']} steps)",
            f"# run:  boxbrowse run {name}" + "".join(f" {v}=..." for v in names),
            f"# vars: {' '.join(names) if names else '(none)'}   (typed values are never stored; you give them at run time)",
            "# Hard stops stay on: a step that matches a hard-stop word is refused unless you edit --confirm in deliberately (a warning prints when you run it)."]
    ftxt = out / f"{name}.txt"
    ftxt.write_text("\n".join(head + [""] + txt) + "\n")
    py = f'''#!/usr/bin/env python3
"""Macro {name} (generated by boxbrowse from habit #{n} on {h["site"]}).
Vars: {", ".join(names) or "(none)"}
Run:  python {name}.py [--session NAME] {" ".join(v + "=..." for v in names)}
Needs a running session:  boxbrowse start --launch --user-data-dir DIR   (or --cdp http://127.0.0.1:PORT)
Hard stops stay on. The generator never adds the confirm option; if you add it by hand, the library prints a warning."""
import sys
from boxbrowse.api import Browser, HardStop, BrowseError, parse_args


def main(argv):
    session, v = parse_args(argv, required={names!r})
    bb = Browser(session=session)
    bb.timer_start({name!r})
    try:
{chr(10).join("    " + l for l in py_body)}
    except HardStop as e:
        print("STOPPED at a hard stop (needs the owner's approval): " + str(e))
        sys.exit(3)
    except BrowseError as e:
        print("FAILED: " + str(e))
        sys.exit(1)
    finally:
        bb.timer_stop()


if __name__ == "__main__":
    main(sys.argv[1:])
'''
    fpy = out / f"{name}.py"
    fpy.write_text(py)
    os.chmod(fpy, 0o755)
    msg = f"saved {ftxt} and {fpy} ({h['length']} steps, vars: {', '.join(names) or 'none'})"
    if stop_at:
        msg += f"\nnote: step {stop_at} is a hard stop; the macro will stop there with exit code 3"
    return msg, {"txt": str(ftxt), "py": str(fpy), "vars": names}

def macro_list(outdir=None):
    out = Path(outdir) if outdir else flows_dir()
    rows = []
    for p in sorted(out.glob("*.txt")):
        first = p.read_text().splitlines()[:3]
        vs = next((l.split(":", 1)[1].strip() for l in first if l.startswith("# vars:")), "")
        rows.append(f"{p.stem}  {vs}")
    return "\n".join(rows) or "no flows yet", {"flows": rows}

# ---------- flow loading ----------
def resolve_flow(name):
    p = Path(name)
    if p.exists():
        return p
    for cand in (flows_dir() / name, flows_dir() / (name + ".txt")):
        if cand.exists():
            return cand
    raise FileNotFoundError(f"flow {name!r} not found (looked for the path and in {flows_dir()})")

def parse_vars(tokens):
    vs, rest = {}, []
    for t in tokens:
        m = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)=(.*)", t, re.S)
        if m and not t.startswith("--"):
            vs[m.group(1)] = m.group(2)
        else:
            rest.append(t)
    return vs, rest

IF_RX = re.compile(r"#\s*if\s+\$?([A-Za-z_]\w*)\s*$", re.I)
ENDIF_RX = re.compile(r"#\s*endif\s*$", re.I)

def load_flow(name, vars=None):
    """Return (actions, warnings). Raises ValueError on missing vars.

    `# default NAME=VALUE` sets a default. `# if $NAME` ... `# endif` skips the
    block when NAME is missing or empty (used so an optional image= path is skipped).
    When `image` is a non-empty path, `image_name` is set to its basename unless already given.
    """
    from .core import parse_tokens
    vars = dict(vars or {})
    path = resolve_flow(name)
    acts, warns, missing = [], [], []
    lines = path.read_text().splitlines()
    for ln in lines:                      # "# default NAME=VALUE" header lines give optional variables a default
        m = re.match(r"#\s*default\s+([A-Za-z_]\w*)=(.*)$", ln.strip())
        if m and m.group(1) not in vars:
            vars[m.group(1)] = m.group(2).strip()
    # An optional file argument may arrive as image="" / image='' (literal quote characters kept by the caller)
    # or as none/null. Treat those, and whitespace, as "no image" so an optional block (# if $image ... # endif) is skipped.
    if "image" in vars:
        _img = str(vars.get("image") or "").strip()
        if len(_img) >= 2 and _img[0] == _img[-1] and _img[0] in "\"'`":
            _img = _img[1:-1].strip()
        if _img.lower() in ("none", "null"):
            _img = ""
        vars["image"] = _img
    if str(vars.get("image") or "").strip() and "image_name" not in vars:
        vars["image_name"] = Path(vars["image"]).name
    skip = 0
    for ln_no, ln in enumerate(lines, 1):
        raw = ln.strip()
        mif = IF_RX.match(raw)
        if mif:
            if skip or not str(vars.get(mif.group(1), "")).strip():
                skip += 1
            continue
        if ENDIF_RX.match(raw):
            if skip:
                skip -= 1
            continue
        ln = raw
        if skip or not ln or ln.startswith("#"):
            continue
        toks = shlex.split(ln)
        out = []
        for t in toks:
            def sub(m):
                if m.group(1) in vars:
                    return str(vars[m.group(1)])
                missing.append(m.group(1)); return m.group(0)
            out.append(VAR_RX.sub(sub, t))
        a = parse_tokens(out)
        a["line"] = ln_no
        if a["opts"].get("confirm"):
            warns.append(f"WARNING: {path.name} line {ln_no} uses --confirm: hard stops are bypassed on this step ({ln})")
        acts.append(a)
    if missing:
        raise ValueError("missing variables: " + ", ".join(dict.fromkeys(missing)) + "  (give them as name=value)")
    return acts, warns


# ---------- command wrappers shared by CLI (no daemon needed), HTTP and MCP ----------
def timing_cmd(a, o):
    from . import timing
    sub = a[0] if a else "report"
    if sub != "report":
        raise ValueError("usage: timing report [LABEL] [--last N]")
    return timing.report(" ".join(a[1:]) or None, o.get("last"))

def macro_cmd(a, o):
    sub = a[0] if a else ""
    if sub == "save":
        fh = o.get("from_habit", o.get("from-habit"))
        if len(a) < 2 or fh is None:
            raise ValueError("usage: macro save NAME --from-habit N [--site DOMAIN] [--outdir DIR]")
        site = o.get("site") or (a[2] if len(a) > 2 else None)
        return macro_save(a[1], int(fh), site, o.get("outdir"))
    if sub == "list":
        return macro_list(o.get("outdir"))
    raise ValueError("usage: macro save NAME --from-habit N | macro list")

def pack_cmd(a, o):
    from . import sites
    from .config import usage_path
    sub = a[0] if a else ""
    if sub == "init":
        if len(a) < 2:
            raise ValueError("usage: pack init DOMAIN [--mode full|learned|auto]")
        dom = a[1].lower()
        p = sites.sites_dir() / f"{dom}.yaml"
        if p.exists() and not o.get("force"):
            raise ValueError(f"{p} already exists (use --force to overwrite)")
        try:
            usage = json.loads(usage_path().read_text())
        except Exception:
            usage = {}
        pack = sites.init_pack(dom, usage, mode=o.get("mode", "full"))
        path = sites.write_pack(pack)
        return f"wrote {path} ({len(pack['pin'])} pinned from usage.json; edit it to add fields and hide rules)", {"path": str(path)}
    if sub == "show":
        pk = sites.load_pack(a[1]) if len(a) > 1 else None
        if not pk:
            return "no pack for that site", {}
        return open(pk["_path"]).read(), {"path": pk["_path"]}
    if sub == "list":
        return "\n".join(sorted(x.name for x in sites.sites_dir().glob("*.y*ml"))) or "no site packs yet", {}
    raise ValueError("usage: pack init DOMAIN | pack show DOMAIN | pack list")
