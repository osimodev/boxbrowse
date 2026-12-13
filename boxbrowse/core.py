"""boxbrowse core: one Session object, one action schema.

Action (JSON in):  {"cmd": "click", "args": ["12"], "opts": {"confirm": false}}
Result (JSON out): {"ok": true, "cmd": "click", "text": "...human summary...", "url": "...", "title": "...",
                    "data": {...}, "ms": 41}
The CLI, the HTTP API and the MCP wrapper all speak exactly this.
"""
import json, os, re, shlex, time, uuid
from pathlib import Path
from urllib.parse import urlparse

from . import safety
from .config import downloads_dir, protected_dirs, chrome_path
from .learn import Usage, signature, page_key
from . import sites as sitepacks, timing as timinglog
from .seqlog import SeqLogger, LOGGED

JS = (Path(__file__).parent / "snap.js").read_text()

class ActionError(Exception):
    pass

class HardStop(ActionError):
    pass

def _fmt_head(h):
    k = h["kind"]
    if k == "heading":
        lv = h.get("level")
        lv = int(lv) if isinstance(lv, (int, float)) and lv == lv else 2
        return "#" * max(1, min(lv, 4)) + " " + h["text"]
    return {"alert": "! ", "dialog": "▣ ", "tooltip": "💬 "}.get(k, "! ") + h["text"]

def _fmt_item(it, star=False):
    s = f'[{it["id"]}] {it["role"]} "{it["name"]}"'
    if it.get("peek"):
        s = f'[{it["id"]}] needs-peek: {it["peek"]} — {it["role"]} "{it["name"]}"'
    if (it.get("dup") or it["name"].startswith("unlabeled")) and it.get("ctx"):
        s += f' near "{it["ctx"]}"'
    if it.get("state"):
        s += f' ({it["state"]})'
    if it.get("frame"):
        s += f' ⟨frame {it["frame"]}⟩'
    if star:
        s = "★ " + s
    return s

class Session:
    def __init__(self, launch=False, user_data_dir=None, cdp=None, headed=False, chrome=None, proxy=None,
                 settle_ms=None, max_lines=None):
        from playwright.sync_api import sync_playwright
        self.events = []           # page events since the last action report
        self.dialog_arm = None     # {"accept": bool, "text": str, "confirm": bool} for the next JS dialog
        self.images = False
        self._new_tab = None
        self.timer = None          # {"label","t0"} while `timer start` is active
        self.seq = SeqLogger(rules_for=sitepacks.abstract_rules)
        self.view_mode = "full"
        self._step = {}
        self.sid = self.seq.sid
        self.pw = sync_playwright().start()
        self.mode = "cdp" if cdp else "launch"
        self.settle = (settle_ms if settle_ms is not None else int(os.environ.get("BOXBROWSE_SETTLE_MS", "150"))) / 1000
        self.max_lines = max_lines or int(os.environ.get("BOXBROWSE_MAX_LINES", "120"))
        self.usage = Usage()
        self.downloads = []
        self.id_map = {}      # id -> frame
        self.items = {}       # id -> item (from last snap/peek)
        self.next_id = 0
        self.doc_token = None
        if cdp:
            self.browser = self.pw.chromium.connect_over_cdp(cdp)
            self.context = self.browser.contexts[0] if self.browser.contexts else self.browser.new_context()
        else:
            if not user_data_dir:
                raise ActionError("--launch needs --user-data-dir")
            ud = Path(user_data_dir).expanduser().resolve()
            for p in protected_dirs():
                if ud == p or p in ud.parents:
                    raise ActionError(f"refusing to launch on protected profile dir {ud} (BOXBROWSE_PROTECTED_DIRS)")
            if (ud / "SingletonLock").is_symlink() or (ud / "SingletonLock").exists():
                raise ActionError(f"profile {ud} looks in use by another Chrome (SingletonLock); use --cdp to attach instead")
            ud.mkdir(parents=True, exist_ok=True)
            args = ["--no-first-run", "--no-default-browser-check", "--password-store=basic",
                    "--disable-dev-shm-usage", "--disable-features=Translate,MediaRouter,OptimizationHints",
                    "--renderer-process-limit=4", "--disable-blink-features=AutomationControlled"]
            kw = dict(headless=not headed, args=args, accept_downloads=True, ignore_default_args=["--enable-automation"], viewport={"width": 1280, "height": 900})
            exe = chrome or chrome_path()
            if exe:
                kw["executable_path"] = exe
            if proxy:
                kw["proxy"] = {"server": proxy}
            self.context = self.pw.chromium.launch_persistent_context(str(ud), **kw)
            self.browser = None
        self.own_pages = []
        if cdp:
            # Attached to someone else's window: never touch their tabs. Work in our own new tab only.
            self.page = self.context.new_page()
            self.own_pages.append(self.page)
            self._hook(self.page)
            self.context.on("page", self._on_new_page_cdp)
        else:
            for p in self.context.pages:
                self._hook(p)
            self.context.on("page", self._on_new_page)
            self.page = self.context.pages[0] if self.context.pages else self.context.new_page()
        self._new_tab = None

    # ---------- plumbing ----------
    def _hook(self, page):
        page.on("download", self._on_download)
        page.on("dialog", self._on_dialog)
        page.on("framenavigated", lambda f: f == f.page.main_frame and self.events.append(f"navigated: {f.url[:120]}"))
        page.on("pageerror", lambda e: self.events.append(f"page error: {str(e)[:100]}"))

    def _on_dialog(self, d):
        """JS alert/confirm/prompt/beforeunload. Default: alerts accepted, confirm/prompt dismissed (safe)
        unless armed with `dialog accept [text]`. Accepting a confirm that matches a hard-stop word needs --confirm."""
        arm, self.dialog_arm = self.dialog_arm, None
        accept = d.type in ("alert", "beforeunload")
        text = None
        if arm:
            accept, text = arm["accept"], arm.get("text")
            if accept and d.type == "confirm" and not arm.get("confirm") and safety.check(d.message):
                accept = False
                self.events.append("dialog accept refused by hard stop (re-arm with --confirm)")
        try:
            (d.accept(text) if (accept and text is not None) else d.accept()) if accept else d.dismiss()
        except Exception:
            pass
        self.events.append(f'dialog {d.type}: "{d.message[:120]}" -> {"accepted" if accept else "dismissed"}' + (f' with "{text}"' if text else ""))

    def _on_new_page_cdp(self, page):
        """In attach mode only follow popups that our own tab opened."""
        try:
            op = page.opener()
        except Exception:
            op = None
        if op is not None and op in self.own_pages:
            self.own_pages.append(page)
            self._on_new_page(page)

    def _on_new_page(self, page):
        self._hook(page)
        self._new_tab = page
        self.events.append(f"new tab/popup opened: {page.url[:100]}")

    def _on_download(self, d):
        dest = downloads_dir() / d.suggested_filename
        try:
            d.save_as(str(dest))
            self.downloads.append({"file": str(dest), "url": d.url, "time": time.time()})
            self.events.append(f"download saved: {dest}")
        except Exception as e:
            self.downloads.append({"error": str(e), "url": d.url})

    def _frames(self):
        out = []
        main = self.page.main_frame
        for f in self.page.frames:
            if f.is_detached():
                continue
            label = None
            if f is not main:
                label = urlparse(f.url).hostname or f.name or "iframe"
            out.append((f, label))
        return out

    def _walk(self, mode):
        """Run the walker in every frame. mode='snap' renumbers from 1; 'peek' keeps ids, numbers new ones."""
        if mode == "snap":
            self.doc_token = uuid.uuid4().hex[:8]
            self.next_id = 0
            self.id_map = {}
        items, heads, main_same = [], [], True
        for fi, (f, label) in enumerate(self._frames()):
            try:
                r = f.evaluate(JS, {"mode": mode, "start": self.next_id, "docToken": self.doc_token, "images": self.images})
            except Exception:
                continue
            if f is self.page.main_frame:
                main_same = r["sameDoc"]
            self.next_id = max(self.next_id, r["next"])
            for it in r["items"]:
                it["frame"] = label
                it["fi"] = fi
                self.id_map[it["id"]] = f
                items.append(it)
            for h in r["heads"]:
                h["frame"] = label
                h["fi"] = fi
                heads.append(h)
        if any(i.get("modal") for i in items):
            hidden = [i for i in items if not i.get("modal")]
            items = [i for i in items if i.get("modal")]
            self.hidden_heads = [h for h in heads if not h.get("modal")]
            heads = [h for h in heads if h.get("modal")]
            self.bg_hidden = len(hidden)
            self.hidden_items = hidden
        else:
            self.bg_hidden = 0
            self.hidden_items = []
            self.hidden_heads = []
        return items, heads, main_same

    def _rank(self, items):
        scores = self.usage.scores_for(self.page.url)
        for it in items:
            it["score"] = round(scores.get(signature(it), 0.0), 3)
            it["star"] = it["score"] >= float(os.environ.get("BOXBROWSE_STAR_SCORE", "2"))
        return scores

    AUTO_MIN_USES = int(os.environ.get("BOXBROWSE_AUTO_MIN_USES", "6"))
    AUTO_MIN_ELEMENTS = int(os.environ.get("BOXBROWSE_AUTO_MIN_ELEMENTS", "3"))

    def resolve_mode(self, opts):
        """full | learned for this page: --all forces full; else --mode, else site pack `mode`, else $BOXBROWSE_MODE, else full."""
        if opts.get("all"):
            return "full"
        m = opts.get("mode") or (sitepacks.load_pack(self.page.url) or {}).get("mode") or os.environ.get("BOXBROWSE_MODE") or "full"
        if m == "auto":
            self.usage.reload()
            ents = self.usage.data.get(page_key(self.page.url), {})
            uses = sum(e.get("n", 0) for e in ents.values())
            m = "learned" if (uses >= self.AUTO_MIN_USES and len(ents) >= self.AUTO_MIN_ELEMENTS) else "full"
        if m not in ("full", "learned"):
            raise ActionError("--mode must be full, learned or auto")
        return m

    def _learned_filter(self, items):
        """Keep hard-stop buttons, pinned and previously-used elements; drop pack-hidden ones. Returns (kept, hidden_count)."""
        pack = sitepacks.load_pack(self.page.url)
        pin, hide = sitepacks.view_rules(pack, self.page.url)
        self._rank(items)
        kept = []
        for i in items:
            nm = i["name"]
            if safety.check(nm):
                i["why"] = "hard-stop"; kept.append(i)
            elif pin(nm):
                i["pinned"] = True; kept.append(i)
            elif hide(nm):
                continue
            elif i["score"] > 0:
                kept.append(i)
        return kept, len(items) - len(kept)

    def _render(self, items, heads, limit=None, all_=False, mode="full"):
        limit = None if all_ else (limit or self.max_lines)
        self._rank(items)
        self.view_mode = mode
        hidden_by_view = 0
        if mode == "learned":
            kept, hidden_by_view = self._learned_filter(items)
            if kept:
                items = kept
                heads = [h for h in heads if h["kind"] != "heading"] + [h for h in heads if h["kind"] == "heading"][:8]
            else:
                hidden_by_view = -1
        from collections import Counter
        cnt = Counter(i["name"].lower() for i in items)
        for i in items:
            i["dup"] = cnt[i["name"].lower()] > 1
        lines = [f"URL: {self.page.url}", f"Title: {self.page.title()}"]
        try:
            pv = self.page.evaluate("""() => { const m = document.querySelector('main,[role=main],article') || document.body;
                return (m ? m.innerText : '').replace(/\\s+/g, ' ').trim().slice(0, 300); }""")
            if pv:
                lines.append("Text: " + pv + ("…" if len(pv) >= 300 else ""))
        except Exception:
            pass
        stars = sorted([i for i in items if i["star"]], key=lambda i: -i["score"])
        if stars:
            lines.append("★ frequently used here:")
            lines += ["  " + _fmt_item(i, True) for i in stars[:10]]
        # interleave headings/alerts with elements by page order
        from collections import Counter
        cnt = Counter(i["name"].lower() for i in items)
        for i in items:
            i["dup"] = cnt[i["name"].lower()] > 1
        seq = [((h["fi"], h["order"]), 0, h) for h in heads] + [((i["fi"], i["id"] - 1), 1, i) for i in items]
        seq.sort(key=lambda t: (t[0], t[1]))
        body, cur_frame = [], None
        for _, kind, x in seq:
            if x.get("frame") != cur_frame:
                cur_frame = x.get("frame")
                body.append(f"-- frame {cur_frame} --" if cur_frame else "-- main page --")
            if kind == 0:
                body.append(_fmt_head(x))
            else:
                body.append(_fmt_item({**x, "frame": None}, x["star"] or x.get("pinned", False)))
        more = 0
        if limit and len(body) > limit:
            more = len(body) - limit
            body = body[:limit]
        lines += body
        if hidden_by_view > 0:
            lines.append(f"(learned view: {hidden_by_view} other elements hidden; `snap --all` shows everything)")
        elif hidden_by_view == -1:
            lines.append("(learned view has nothing for this page yet: showing everything)")
        if getattr(self, "bg_hidden", 0):
            lines.append(f"(a modal dialog is open: {self.bg_hidden} background elements hidden until it closes)")
        if more:
            lines.append(f"(+{more} more lines; `snap --all`, `find \"text\"`, or scroll)")
        return "\n".join(lines)

    def _snap(self, all_=False, limit=None, mode=None):
        items, heads, _ = self._walk("snap")
        self.items = {i["id"]: i for i in items}
        self.heads = heads
        self.events = [e for e in self.events if not e.startswith("navigated:")]
        mode = mode or self.resolve_mode({"all": all_})
        return self._render(items, heads, limit=limit, all_=all_, mode=mode), items

    def _settle(self):
        self.page.wait_for_timeout(int(self.settle * 1000))
        if self.mode != "cdp" and self._new_tab is None and len(self.context.pages) > getattr(self, "_npages", 1):
            self._new_tab = self.context.pages[-1]
        if self._new_tab is not None:
            self.page = self._new_tab
            self._new_tab = None
            note = "(new tab opened and selected)"
        else:
            note = ""
        try:
            self.page.wait_for_load_state("domcontentloaded", timeout=10000)
        except Exception:
            pass
        return note

    def _after(self, msg):
        """After an action: diff against the previous element list, or a fresh summary if the page navigated."""
        note = self._settle()
        prev = self.items
        items, heads, same = self._walk("peek")
        if not same or not prev:
            items, heads, _ = self._walk("snap")
            self.items = {i["id"]: i for i in items}
            self.heads = heads
            summary = self._render(items, heads, limit=40, mode=self.resolve_mode({}))
            ev = "".join("\n» " + e for e in self._drain_events())
            return f"{msg} {note}{ev}\n(page changed; new numbering)\n{summary}".replace("  ", " ")
        now = {i["id"]: i for i in items}
        visible_ids = set(now)
        for h in getattr(self, "hidden_items", []):
            now[h["id"]] = h          # covered by a modal, but still there: not "gone"
        added = [i for i in items if i["id"] not in prev]
        removed = [prev[k] for k in prev if k not in now]
        changed = [i for i in items if i["id"] in prev and (prev[i["id"]]["state"] != i["state"] or prev[i["id"]]["name"] != i["name"])]
        self.items = now
        old_heads = {h["text"] for h in getattr(self, "heads", []) + getattr(self, "prev_hidden_heads", [])}
        self.prev_hidden_heads = list(getattr(self, "hidden_heads", []))
        new_heads = [h for h in heads if h["text"] not in old_heads]
        self.heads = heads
        self._rank(added)
        out = [f"{msg} {note}".strip(), f"URL: {self.page.url} | Title: {self.page.title()}"]
        for e in self._drain_events():
            out.append("» " + e)
        for h in new_heads[:6]:
            out.append(_fmt_head(h))
        for i in changed[:8]:
            out.append("~ " + _fmt_item(i))
        if self.view_mode == "learned" and added:
            kept_added, hid = self._learned_filter(added)
            added = kept_added
            if hid:
                out.append(f"(+{hid} new elements hidden by the learned view; `snap --all`)")
        for i in added[:15]:
            out.append("+ " + _fmt_item(i, i["star"] or i.get("pinned", False)))
        if len(added) > 15:
            out.append(f"+ …{len(added) - 15} more new elements (snap to see all)")
        if removed:
            out.append(f"- {len(removed)} element(s) gone" + (": " + ", ".join(f'[{r["id"]}] {r["name"]}' for r in removed[:5]) if len(removed) <= 5 else ""))
        if not (changed or added or removed or new_heads):
            out.append("(no visible element changes)")
        return "\n".join(out)

    def _item(self, ref, _retry=True):
        """Resolve N, @learned-label or "visible text" to (item, locator). A name/@label that resolves to an element
        the page has since re-rendered (stale data-bb stamp) is re-walked once instead of timing out."""
        ref = str(ref)
        if _retry and not re.fullmatch(r"\d+", ref):
            it, loc = self._item(ref, _retry=False)
            try:
                gone = it.get("id") is not None and loc.count() == 0
            except Exception:
                gone = False
            if gone:
                self._walk("snap")
                return self._item(ref, _retry=False)
            return it, loc
        if re.fullmatch(r"\d+", ref):
            n = int(ref)
            if n not in self.items or n not in self.id_map:
                raise ActionError(f"no element [{n}] in the current snapshot; run `snap`")
            f = self.id_map[n]
            loc = f.locator(f'[data-bb="{n}"]').first
            return self.items[n], loc
        learned = ref.startswith("@")
        text = ref[1:] if learned else ref
        items, _, same = self._walk("peek")
        if not same:
            items, _, _ = self._walk("snap")
        self.items.update({i["id"]: i for i in items})
        self._rank(items)
        t = text.lower().strip()
        exact = [i for i in items if i["name"].lower() == t]
        part = [i for i in items if t in i["name"].lower() and i not in exact]
        cands = exact + part
        if not cands:
            if learned:
                raise ActionError(f'no element labelled "{text}" on this page (see `top` / `snap`)')
            loc = self.page.get_by_text(text).first
            if loc.count() == 0:
                raise ActionError(f'no element with text "{text}"')
            name = loc.inner_text(timeout=2000)[:80]
            return {"id": None, "role": "text", "name": name, "state": "", "key": ""}, loc
        if learned:
            cands.sort(key=lambda i: (-i["score"], i not in exact, not i["inView"], i["id"]))
        else:
            cands.sort(key=lambda i: (i not in exact, not i["inView"], i["id"]))
        it = cands[0]
        if len(cands) > 1 and not learned:
            it = {**it, "ambiguous": len(cands)}
        elif len(cands) > 1 and learned and len([c for c in cands if c["score"] == cands[0]["score"]]) > 1 and cands[0]["score"] == 0:
            it = {**it, "ambiguous": len(cands)}
        return it, self.id_map[it["id"]].locator(f'[data-bb="{it["id"]}"]').first

    def _drain_events(self):
        ev, self.events = self.events, []
        # collapse navigation noise to the last one
        navs = [e for e in ev if e.startswith("navigated:")]
        ev = [e for e in ev if not e.startswith("navigated:")] + navs[-1:]
        return ev[:10]

    def _guard(self, opts, *texts):
        if opts.get("confirm"):
            return
        w = safety.check(*texts)
        if w:
            raise HardStop(f'HARD STOP: target matches "{w}" (spend/refund/delete/sign-out). Re-run with --confirm only if the owner approved this exact step.')

    def _learn(self, it, action):
        if it.get("id") is not None:
            try:
                # key on the page the element was on (a click may navigate away before we get here)
                self.usage.bump(getattr(self, "_pre_url", "") or self.page.url, it, action)
            except Exception:
                pass

    # ---------- commands ----------
    def execute(self, action):
        cmd = action.get("cmd", "")
        args = [str(a) for a in action.get("args", [])]
        opts = action.get("opts", {}) or {}
        t0 = time.time()
        fn = getattr(self, "cmd_" + cmd.replace("-", "_"), None)
        res = {"ok": True, "cmd": cmd}
        try:
            self._npages = len(self.context.pages)
        except Exception:
            self._npages = 1
        try:
            pre_url = self.page.url
        except Exception:
            pre_url = ""
        self._step = {}
        self._pre_url = pre_url
        try:
            if not fn:
                raise ActionError(f"unknown command {cmd!r}; try `help`")
            if cmd == "click" and opts.get("confirm") and not opts.get("sg_checked"):
                from . import sendguard          # duplicate-send guard for HTTP/MCP callers (cli.py already ran it for CLI callers)
                out = sendguard.server_click(self, args, opts, fn)
            else:
                out = fn(args, opts)
            if isinstance(out, tuple):
                res["text"], res["data"] = out
            else:
                res["text"] = out
        except HardStop as e:
            res.update(ok=False, error=str(e), hardstop=True)
        except ActionError as e:
            res.update(ok=False, error=str(e) if cmd == "run" else str(e)[:600])
        except Exception as e:
            res.update(ok=False, error=f"{type(e).__name__}: {str(e).splitlines()[0][:300]}")
        try:
            res["url"], res["title"] = self.page.url, self.page.title()
        except Exception:
            pass
        res["ms"] = int((time.time() - t0) * 1000)
        self._log_command(cmd, args, opts, res, pre_url)
        return res

    def _log_command(self, cmd, args, opts, res, pre_url):
        """Timing for every command; action sequence for the habit miner. Never raises."""
        try:
            if cmd in ("timer", "close"):
                if cmd == "close":
                    self.seq.end_segment()
                return
            shown = list(args)
            if cmd == "type" and len(shown) > 1:
                shown = [shown[0], f"<{len(' '.join(shown[1:]))} chars>"]
            rec = {"type": "step", "ts": time.time(), "sid": self.sid, "cmd": cmd, "args": " ".join(shown)[:80],
                   "ms": res["ms"], "ok": res["ok"], "hardstop": bool(res.get("hardstop"))}
            if self.timer:
                rec["run"], rec["run_t0"] = self.timer["label"], self.timer["t0"]
            timinglog.log(rec)
            if cmd in LOGGED and (res["ok"] or res.get("hardstop")):
                st = dict(self._step)
                st.update(cmd=cmd, ms=res["ms"], t=round(time.time(), 2), page=page_key(pre_url) if pre_url else "",
                          hardstop=bool(res.get("hardstop")), confirm=bool(opts.get("confirm")) and res["ok"])
                if cmd == "open":
                    st["url_raw"] = " ".join(args)
                if cmd in ("find", "dialog"):
                    st["text"] = " ".join(args)
                if cmd == "press":
                    st["key"] = args[0] if args else "Enter"
                if cmd == "read":
                    st["text"] = ""
                if cmd == "type":
                    st["enter"] = bool(opts.get("enter"))
                if cmd == "check":
                    st["off"] = bool(opts.get("off"))
                self.seq.record(st, res.get("url") if cmd == "open" else pre_url)
        except Exception:
            pass

    def cmd_help(self, a, o):
        return ("commands: open URL | snap [--all] | click N|@label|\"text\" | type N \"text\" [--enter] [--append] | "
                "select N \"option\" | check N [--off] | press KEY | hover N | scroll [down|up|top|bottom|N] | "
                "wait text|sel|nav|idle|gone|ms X [--timeout MS] | read [--max N] | find \"text\" | top | tabs | tab N | "
                "newtab [URL] | back | forward | reload | shot [path] [--full] | eval JS | upload N path | downloads | "
                "status | run FILE|NAME [var=value ...] | timer start LABEL|stop | timing report [LABEL] | habits [site] | "
                "macro save NAME --from-habit N | pack init DOMAIN | read --fields | snap --mode full|learned|auto | close | dialog accept|dismiss [text] | events | drag N M | frames | describe-image N | "
                "ocr [N] | peek [N] [--base64] | snap --images.  Add --confirm to pass a hard stop.")

    def cmd_status(self, a, o):
        return f"mode={self.mode} tabs={len(self.context.pages)} elements={len(self.items)} downloads={len(self.downloads)}"

    def cmd_open(self, a, o):
        url = a[0]
        if not re.match(r"^[a-z]+:", url):
            url = "https://" + url
        self.page.goto(url, wait_until="domcontentloaded", timeout=int(o.get("timeout", 30000)))
        try:
            self.page.wait_for_load_state("load", timeout=3000)
        except Exception:
            pass
        text, items = self._snap(limit=o.get("max"), mode=self.resolve_mode(o))
        return text, {"items": items}

    def cmd_snap(self, a, o):
        self.images = bool(o.get("images"))
        text, items = self._snap(all_=o.get("all"), limit=o.get("max"), mode=self.resolve_mode(o))
        return text, {"items": items}

    def _note(self, it, **kw):
        nm = (it.get("name") or "").lower()
        same = sum(1 for x in self.items.values() if (x.get("name") or "").lower() == nm)
        self._step = {"role": it.get("role", ""), "name": it.get("name", ""), "dup": it.get("ambiguous") or (same if same > 1 else 0)}
        self._step.update(kw)

    def cmd_click(self, a, o):
        it, loc = self._item(" ".join(a))
        self._note(it)
        self._guard(o, it["name"], it.get("state"))
        try:
            loc.click(timeout=int(o.get("timeout", 5000)))
        except Exception as e:
            if "intercepts pointer" in str(e) or "not visible" in str(e) or "outside of the viewport" in str(e):
                loc.click(timeout=3000, force=True)
            else:
                raise
        self._learn(it, "click")
        amb = f' (WARNING: {it["ambiguous"]} elements matched; picked the first; use a number from `snap` or `find` to be exact)' if it.get("ambiguous") else ""
        return self._after(f'clicked [{it["id"]}] {it["role"]} "{it["name"]}"{amb}')

    def cmd_hover(self, a, o):
        it, loc = self._item(" ".join(a))
        self._note(it)
        loc.hover(timeout=5000)
        return self._after(f'hovered [{it["id"]}] "{it["name"]}"')

    def cmd_type(self, a, o):
        if len(a) < 2:
            raise ActionError('usage: type N "text"')
        it, loc = self._item(a[0])
        text = " ".join(a[1:])
        self._note(it, len=len(text))
        self._guard(o, it["name"])
        if o.get("enter"):
            self._guard_enter(o, loc)
        if o.get("append"):
            loc.press("End"); loc.press_sequentially(text)
        else:
            loc.fill(text, timeout=int(o.get("timeout", 5000)))
        if o.get("enter"):
            loc.press("Enter")
        self._learn(it, "type")
        shown = "••••" if "password" in it.get("key", "") else text[:40]
        return self._after(f'typed "{shown}" into [{it["id"]}] "{it["name"]}"' + (" + Enter" if o.get("enter") else ""))

    def _guard_enter(self, o, loc=None):
        if o.get("confirm"):
            return
        js = """(el) => { el = el || document.activeElement; const f = el && el.form; if (!f) return '';
                 const b = f.querySelector('button[type=submit],input[type=submit],button:not([type])');
                 return b ? (b.innerText || b.value || b.getAttribute('aria-label') || '') : ''; }"""
        try:
            sub = loc.evaluate(js) if loc else self.page.evaluate(f"({js})(null)")
        except Exception:
            sub = ""
        self._guard(o, sub)

    def cmd_select(self, a, o):
        it, loc = self._item(a[0])
        opt = " ".join(a[1:])
        self._note(it, value=opt)
        self._guard(o, it["name"], opt)
        native = loc.evaluate("el => el.tagName === 'SELECT'")
        if native:
            try:
                loc.select_option(label=opt, timeout=3000)
            except Exception:
                loc.select_option(opt, timeout=3000)
        else:
            # custom dropdown / combobox: open it (unless already open), then pick the option by its label
            if "expanded" not in (it.get("state") or "").split(", "):
                loc.click(timeout=3000)
                self.page.wait_for_timeout(100)
            frame = self.id_map.get(it["id"], self.page.main_frame)
            cand = frame.get_by_role("option", name=opt, exact=True)
            if cand.count() == 0:
                cand = frame.get_by_role("option", name=opt)
            if cand.count() == 0:
                cand = frame.get_by_role("menuitem", name=opt)
            if cand.count() == 0:
                cand = frame.get_by_text(opt, exact=True)
            cand.first.click(timeout=3000)
        self._learn(it, "select")
        return self._after(f'selected "{opt}" in [{it["id"]}] "{it["name"]}"')

    def cmd_check(self, a, o):
        it, loc = self._item(a[0])
        self._note(it)
        self._guard(o, it["name"])
        try:
            (loc.uncheck if o.get("off") else loc.check)(timeout=3000)
        except Exception:
            (loc.uncheck if o.get("off") else loc.check)(timeout=3000, force=True)
        self._learn(it, "check")
        return self._after(f'{"un" if o.get("off") else ""}checked [{it["id"]}] "{it["name"]}"')

    def cmd_press(self, a, o):
        key = a[0] if a else "Enter"
        if key.lower() == "enter":
            self._guard_enter(o)
        self.page.keyboard.press(key)
        return self._after(f"pressed {key}")

    def cmd_scroll(self, a, o):
        d = (a[0] if a else "down").lower()
        if d.isdigit() and int(d) in self.items:
            self._item(d)[1].scroll_into_view_if_needed(timeout=3000)
        elif d == "top":
            self.page.evaluate("window.scrollTo(0,0)")
        elif d == "bottom":
            self.page.evaluate("window.scrollTo(0,document.body.scrollHeight)")
        elif d == "up":
            self.page.mouse.wheel(0, -800)
        else:
            self.page.mouse.wheel(0, int(a[1]) if len(a) > 1 and a[1].isdigit() else 800)
        return self._after(f"scrolled {d}")

    def cmd_wait(self, a, o):
        if not a:
            raise ActionError("usage: wait text|sel|nav|idle|gone|ms X [--timeout MS]")
        kind, arg = a[0], " ".join(a[1:])
        to = int(o.get("timeout", 10000))
        t0 = time.time()
        if kind == "text":
            self.page.get_by_text(arg).first.wait_for(state="visible", timeout=to)
        elif kind == "gone":
            self.page.get_by_text(arg).first.wait_for(state="hidden", timeout=to)
        elif kind in ("sel", "selector"):
            self.page.wait_for_selector(arg, timeout=to)
        elif kind in ("nav", "url"):
            if arg:
                self.page.wait_for_url(re.compile(re.escape(arg)), timeout=to)
            else:
                self.page.wait_for_event("framenavigated", timeout=to)
        elif kind == "idle":
            self.page.wait_for_load_state("networkidle", timeout=to)
        elif kind in ("ms", "sleep"):
            time.sleep(min(max(int(arg or 0), 0), 10000) / 1000)
        else:
            raise ActionError(f"unknown wait kind {kind}")
        return f"waited for {kind} {arg!r}: {int((time.time() - t0) * 1000)} ms"

    def cmd_read(self, a, o):
        """Main text. Prefers an open dialog / side panel / drawer on top of the page; `--page` forces the whole page."""
        mx = int(o.get("max", 4000))
        js = """(wholePage) => {
          const vw = innerWidth, vh = innerHeight;
          let panel = null;
          if (!wholePage) {
            const dl = [...document.querySelectorAll('dialog[open],[role=dialog],[role=alertdialog],[aria-modal=true]')]
              .filter(e => e.checkVisibility && e.checkVisibility() && e.innerText.trim().length > 20);
            if (dl.length) panel = dl[dl.length - 1];
            else {
              let best = null, bz = -1;
              for (const e of document.querySelectorAll('body *')) {
                const cs = getComputedStyle(e);
                if (cs.position !== 'fixed' && cs.position !== 'sticky') continue;
                const r = e.getBoundingClientRect();
                if (r.width * r.height < 0.2 * vw * vh || r.width > vw * 0.99 && r.height < 120) continue;
                const z = parseInt(cs.zIndex) || 0;
                if (e.innerText.trim().length > 80 && z >= bz) { best = e; bz = z; }
              }
              // only treat as a panel if it is not the whole-page wrapper
              if (best && best.innerText.length < document.body.innerText.length * 0.9) panel = best;
            }
          }
          let m = panel || document.querySelector('main,[role=main],article,#content,#main') || document.body;
          // some sites have an empty/tiny <main>; fall back to the whole body when it holds most of the text
          if (!panel && m !== document.body && m.innerText.trim().length < 0.4 * document.body.innerText.trim().length) m = document.body;
          return {text: (m.innerText || '').replace(/\\n{3,}/g, '\\n\\n'), panel: panel ? (panel.getAttribute('aria-label') || panel.tagName.toLowerCase() + '.' + String(panel.className).slice(0, 40)) : ''};
        }"""
        for attempt in range(3):
            try:
                r = self.page.evaluate(js, bool(o.get("page")))
                break
            except Exception as e:
                if "context was destroyed" in str(e) and attempt < 2:
                    self.page.wait_for_load_state("domcontentloaded", timeout=10000)
                    continue
                raise
        t = r["text"]
        if o.get("fields"):
            pack = sitepacks.load_pack(self.page.url)
            if not pack or not pack.get("fields"):
                raise ActionError(f"no fields defined for {sitepacks.host_of(self.page.url)}: add sites/<domain>.yaml with a `fields:` section (see `pack init`)")
            f = sitepacks.extract_fields(pack, t)
            return sitepacks.fmt_fields(f), {"fields": f, "panel": r["panel"]}
        head = f"(reading open panel: {r['panel']}; `read --page` for the whole page)\n" if r["panel"] else ""
        return head + t[:mx] + (f"\n…(+{len(t) - mx} chars; read --max N)" if len(t) > mx else ""), {"chars": len(t), "panel": r["panel"]}

    def cmd_find(self, a, o):
        q = " ".join(a).lower()
        items, _, _ = self._walk("snap")          # always a fresh walk: field values change without the element list changing
        self.items.update({i["id"]: i for i in items})
        hits = [_fmt_item(i) for i in items if q in i["name"].lower() or q in (i.get("state") or "").lower()]
        txt = ""
        for f, _ in self._frames():
            try:
                txt += "\n" + f.evaluate("() => document.body ? document.body.innerText : ''")
            except Exception:
                pass
        snippets = []
        low = txt.lower()
        pos = low.find(q)
        while pos >= 0 and len(snippets) < 8:
            snippets.append("… " + txt[max(0, pos - 60):pos + len(q) + 60].replace("\n", " ") + " …")
            pos = low.find(q, pos + len(q))
        out = ["elements:"] + (hits[:20] or ["  (none)"]) + ["text:"] + (snippets or ["  (none)"])
        return "\n".join(out), {"elements": len(hits), "text_hits": len(snippets)}

    def cmd_top(self, a, o):
        rows = self.usage.top(self.page.url, int(a[0]) if a else 15)
        if not rows:
            return "no learned actions for this page pattern yet"
        return "most-used here (use `click @label`):\n" + "\n".join(
            f'  {s:6.2f}  {e["role"]} "{e["name"]}"  x{e["n"]}  {",".join(e.get("actions", {}))}' for s, sig, e in rows), {"top": [{"score": s, "sig": g, **e} for s, g, e in rows]}

    def cmd_tabs(self, a, o):
        return "\n".join(f'{"*" if p == self.page else " "}[{i}] {"(own) " if p in self.own_pages or self.mode != "cdp" else "(not ours, hands off) "}{p.title()[:60] if (p in self.own_pages or self.mode != "cdp") else ""} — {p.url if (p in self.own_pages or self.mode != "cdp") else "(hidden)"}' for i, p in enumerate(self.context.pages))

    def cmd_tab(self, a, o):
        tgt = self.context.pages[int(a[0])]
        if self.mode == "cdp" and tgt not in self.own_pages:
            raise ActionError("refusing to switch to a tab boxbrowse did not open (attach mode never touches existing tabs)")
        self.page = tgt
        self.page.bring_to_front()
        return self._snap(limit=40)[0]

    def cmd_newtab(self, a, o):
        self.page = self.context.new_page()
        self.own_pages.append(self.page)
        self._hook(self.page)
        self._new_tab = None
        if a:
            return self.cmd_open(a, o)
        return "new blank tab"

    def cmd_back(self, a, o):
        self.page.go_back(wait_until="domcontentloaded"); return self._snap(limit=40)[0]

    def cmd_forward(self, a, o):
        self.page.go_forward(wait_until="domcontentloaded"); return self._snap(limit=40)[0]

    def cmd_reload(self, a, o):
        self.page.reload(wait_until="domcontentloaded"); return self._snap(limit=40)[0]

    def cmd_shot(self, a, o):
        path = a[0] if a else str(downloads_dir() / f"shot-{int(time.time())}.png")
        self.page.screenshot(path=path, full_page=bool(o.get("full")))
        return f"screenshot saved: {path}", {"path": path}

    def cmd_eval(self, a, o):
        r = self.page.evaluate(" ".join(a))
        return json.dumps(r, default=str)[:4000], {"result": r}

    def cmd_upload(self, a, o):
        it, loc = self._item(a[0])
        self._note(it)
        paths = a[1:]
        for p in paths:
            if not Path(p).exists():
                raise ActionError(f"file not found: {p}")
        try:
            loc.set_input_files(paths, timeout=3000)
        except Exception:
            with self.page.expect_file_chooser(timeout=5000) as fc:
                loc.click()
            fc.value.set_files(paths)
        self._learn(it, "upload")
        return self._after(f'uploaded {", ".join(Path(p).name for p in paths)} to [{it["id"]}] "{it["name"]}"')

    def cmd_dialog(self, a, o):
        if not a or a[0] not in ("accept", "dismiss"):
            raise ActionError('usage: dialog accept ["prompt text"] [--confirm] | dialog dismiss  (arms the NEXT alert/confirm/prompt)')
        self.dialog_arm = {"accept": a[0] == "accept", "text": " ".join(a[1:]) or None, "confirm": bool(o.get("confirm"))}
        return f"next dialog will be {a[0]}ed" + (f' with "{self.dialog_arm["text"]}"' if self.dialog_arm["text"] else "")

    def cmd_events(self, a, o):
        self.page.wait_for_timeout(30)
        ev = self._drain_events()
        return "\n".join(ev) or "(no new events)"

    def cmd_drag(self, a, o):
        src, sl = self._item(a[0])
        dst, dl = self._item(a[1])
        self._note(src)
        try:
            sl.drag_to(dl, timeout=int(o.get("timeout", 1500)))
        except Exception as e:
            if "intercepts pointer" in str(e) or "Timeout" in str(e):
                sl.drag_to(dl, timeout=3000, force=True)
            else:
                raise
        self._learn(src, "drag")
        return self._after(f'dragged [{src["id"]}] "{src["name"]}" onto ' + (f'[{dst["id"]}] ' if dst["id"] else "") + f'"{dst["name"]}"')

    def cmd_frames(self, a, o):
        return "\n".join(f'[{i}] {lbl or "main"} — {f.url[:100]}' for i, (f, lbl) in enumerate(self._frames()))

    def cmd_describe_image(self, a, o):
        it, loc = self._item(a[0])
        info = loc.evaluate("""el => ({tag: el.tagName.toLowerCase(), src: el.currentSrc || el.src || el.getAttribute('src') || '',
            alt: el.getAttribute('alt') || el.getAttribute('aria-label') || '', title: el.title || '',
            natural: el.naturalWidth ? el.naturalWidth + 'x' + el.naturalHeight : '',
            shown: Math.round(el.getBoundingClientRect().width) + 'x' + Math.round(el.getBoundingClientRect().height),
            bg: getComputedStyle(el).backgroundImage !== 'none' ? getComputedStyle(el).backgroundImage.slice(0, 200) : ''})""")
        crop = downloads_dir() / f"element-{it['id']}.png"
        try:
            loc.screenshot(path=str(crop), timeout=5000)
            info["crop"] = str(crop)
        except Exception:
            pass
        lines = [f'[{it["id"]}] {it["role"]} "{it["name"]}"'] + [f"  {k}: {v}" for k, v in info.items() if v]
        lines.append("  (open the crop file with an image viewer/vision tool if the label is not enough)")
        return "\n".join(lines), info

    def cmd_peek(self, a, o):
        """Last resort: give the bot the pixels. `peek N` crops one element, `peek` the viewport. Logged in usage.json."""
        ts = int(time.time() * 1000)
        if a:
            it, loc = self._item(a[0])
            path = Path(o.get("out") or downloads_dir() / f"peek-{it['id']}-{ts}.png")
            loc.scroll_into_view_if_needed(timeout=3000)
            loc.screenshot(path=str(path), timeout=5000, scale="css")
            reason = it.get("peek") or f'{it["role"]} "{it["name"]}" (no needs-peek mark)'
        else:
            path = Path(o.get("out") or downloads_dir() / f"peek-viewport-{ts}.png")
            self.page.screenshot(path=str(path), scale="css")
            reason = "viewport"
        try:
            self.usage.log_peek(self.page.url, reason)
        except Exception:
            pass
        data = {"path": str(path), "bytes": path.stat().st_size, "reason": reason}
        if o.get("base64"):
            import base64
            data["base64"] = base64.b64encode(path.read_bytes()).decode()
        return f"peek saved: {path} ({data['bytes'] // 1024} KB) — open it with your image viewer/vision tool. Reason: {reason}", data

    def cmd_ocr(self, a, o):
        import shutil, subprocess
        exe = os.environ.get("BOXBROWSE_TESSERACT") or shutil.which("tesseract")
        if not exe:
            raise ActionError("ocr needs the tesseract binary (apt install tesseract-ocr / brew install tesseract)")
        img = downloads_dir() / f"ocr-{int(time.time() * 1000)}.png"
        if a:
            self._item(a[0])[1].screenshot(path=str(img), timeout=5000)
        else:
            self.page.screenshot(path=str(img))
        r = subprocess.run([exe, str(img), "-", "--psm", "6"], capture_output=True, text=True, timeout=60)
        txt = re.sub(r"\n{3,}", "\n\n", r.stdout).strip()
        return (txt[:4000] or "(no text recognised)"), {"image": str(img)}

    def cmd_downloads(self, a, o):
        self.page.wait_for_timeout(50)
        if not self.downloads:
            return f"no downloads yet (they save to {downloads_dir()})"
        return "\n".join(d.get("file") or d.get("error") for d in self.downloads), {"downloads": self.downloads}

    def cmd_run(self, a, o):
        from .habits import load_flow, parse_vars
        vs, rest = parse_vars(a[1:])
        acts, warns = load_flow(a[0], vs)
        return self.run_actions(acts, o, warns)

    def run_actions(self, acts, o, warns=()):
        out, results = list(warns), []
        for act in acts:
            if act["cmd"] == "run":
                raise ActionError("nested run not allowed")
            r = self.execute(act)
            results.append(r)
            line = " ".join([act["cmd"]] + act["args"])
            out.append(f"$ {line}  ({r['ms']} ms)\n" + (r.get("text") or r.get("error", "")))
            if not r["ok"] and not o.get("keep_going"):
                out.append("stopped: step failed")
                break
        ok = all(r["ok"] for r in results)
        if not ok:
            raise ActionError("\n\n".join(out))
        return "\n\n".join(out), {"steps": results}

    def run_lines(self, lines, o):
        acts = [parse_tokens(shlex.split(ln.strip())) for ln in lines if ln.strip() and not ln.strip().startswith("#")]
        return self.run_actions(acts, o)

    def cmd_timer(self, a, o):
        sub = a[0] if a else ""
        if sub == "start":
            if self.timer:
                raise ActionError(f'timer "{self.timer["label"]}" is already running (timer stop first)')
            self.timer = {"label": " ".join(a[1:]) or "run", "t0": time.time()}
            return f'timer "{self.timer["label"]}" started'
        if sub == "stop":
            if not self.timer:
                raise ActionError("no timer running")
            t = self.timer
            self.timer = None
            timinglog.log({"type": "timer", "run": t["label"], "sid": self.sid, "t0": t["t0"], "t1": time.time()})
            self.seq.end_segment()
            return timinglog.report(t["label"])
        raise ActionError("usage: timer start LABEL | timer stop")

    def cmd_timing(self, a, o):
        from .habits import timing_cmd
        return timing_cmd(a, o)

    def cmd_habits(self, a, o):
        from . import habits as H
        return H.habits(a[0] if a else None)

    def cmd_macro(self, a, o):
        from .habits import macro_cmd
        return macro_cmd(a, o)

    def cmd_pack(self, a, o):
        from .habits import pack_cmd
        return pack_cmd(a, o)

    def cmd_close(self, a, o):
        self.shutdown()
        return "closed" if self.mode == "launch" else "closed our own tab(s) and detached (the attached Chrome was left running)"

    def shutdown(self):
        try:
            if self.mode == "launch":
                self.context.close()
            else:
                # cdp mode: close only the tabs we opened, never the user's browser
                for p in list(self.own_pages):
                    try:
                        p.close()
                    except Exception:
                        pass
        finally:
            try:
                self.pw.stop()
            except Exception:
                pass

# ---------- shared parsing (CLI, run files, HTTP all use this) ----------
BOOL_FLAGS = {"--allow-repeat", "--confirm", "--enter", "--append", "--off", "--all", "--full", "--keep-going", "--json", "--images", "--base64", "--page", "--fields", "--force"}
VAL_FLAGS = {"--job", "--run", "--step", "--timeout", "--max", "--session", "--out", "--mode", "--from-habit", "--site", "--last", "--outdir"}

def parse_tokens(tokens):
    args, opts = [], {}
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t in BOOL_FLAGS:
            opts[t[2:].replace("-", "_")] = True
        elif t in VAL_FLAGS and i + 1 < len(tokens):
            v = tokens[i + 1]
            opts[t[2:]] = int(v) if v.isdigit() else v
            i += 1
        else:
            args.append(t)
        i += 1
    cmd = args.pop(0) if args else "help"
    return {"cmd": cmd, "args": args, "opts": opts}
