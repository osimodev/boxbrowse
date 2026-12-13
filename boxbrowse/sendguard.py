"""sendguard: stop a message, form or post from being sent twice when several runs share one browser.

Four layers around a confirmed "Send" click (click <Send> --confirm):
  1. JOB CLAIM     <jobs_dir>/<job>/CLAIM          taken atomically (tmp file + os.link), run id, pid, TTL (default 30 min), stale takeover.
  2. SEND LEDGER   <jobs_dir>/<job>/sent_messages.jsonl   written under a file lock; refuses identical text, identical file hash or a repeated step label.
  3. THREAD CHECK  optional: read the conversation again right before the click and refuse if the same text is already there.
  4. INTEGRATION   the check, the click and the ledger write all run while holding the ledger lock, so two runs cannot interleave.

A "job" is any id you choose for one unit of work (a ticket, a conversation, a customer, a form). Pass it with --job ID (and --run ID for the
caller), or set SENDGUARD_JOB / SENDGUARD_RUN. With no job id, the page URL (without the query string) is hashed into one.

Configuration, all optional. Environment variables win over $BOXBROWSE_HOME/sendguard.json:
  SENDGUARD_JOBS_DIR   where claims and ledgers live (default $BOXBROWSE_HOME/sendguard/jobs)
  SENDGUARD_REQUIRE_CLAIM=1   refuse to send unless the caller holds the claim
  SENDGUARD_DISABLE=1         switch the guard off
  sendguard.json keys: enabled, require_claim, claim_ttl, recent_text_hours, jobs_dir, job_url_regex (first group = job id),
    compose_selector, send_label_regex, message_selector, mine_selector, attachment_selector, time_selector, attach_window_min

Pure standard library (no playwright), so bin/job_claim.py can import it. An INTERNAL error fails open (warning + errors.log);
only a deliberate Block stops a send.
"""
import fcntl, hashlib, json, os, re, socket, sys, tempfile, time, unicodedata
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_TTL = 1800            # claim lifetime, seconds (renewed by every guarded send)
RECENT_ATT_MIN = 10           # "an attachment from us posted in the last N minutes alongside the same text"
RECENT_TEXT_HOURS = 72        # identical text older than this (with a known date) is not a block
EXIT_BLOCK = 5                # exit code of a blocked send
EXIT_HELD = 10                # job_claim.py: claim held by another live run

DEFAULTS = {
    "enabled": True, "require_claim": False, "claim_ttl": DEFAULT_TTL, "recent_text_hours": RECENT_TEXT_HOURS, "attach_window_min": RECENT_ATT_MIN,
    "jobs_dir": "", "job_url_regex": "",
    # page adapter: how to find the draft and (optionally) the existing messages. Defaults suit a plain textarea/contenteditable box.
    "compose_selector": "textarea, [contenteditable=true], [role=textbox]",
    "send_label_regex": r"(?<![a-z0-9])send(?![a-z0-9])",
    "message_selector": "",         # one element per message already in the thread; empty = no thread check, ledger only
    "mine_selector": "",            # CSS selector an ancestor of one of OUR messages matches (empty = nothing is ours)
    "attachment_selector": "",      # elements whose text is the name of a file attached to the draft
    "time_selector": "time[datetime]",   # inside/near a message: an element with an ISO datetime attribute
}

def state_dir():
    home = os.environ.get("BOXBROWSE_HOME") or str(Path.home() / ".boxbrowse")
    p = Path(home) / "sendguard"
    p.mkdir(parents=True, exist_ok=True)
    return p

def load_config():
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads((state_dir().parent / "sendguard.json").read_text()))
    except Exception:
        pass
    if os.environ.get("SENDGUARD_REQUIRE_CLAIM") == "1":
        cfg["require_claim"] = True
    if os.environ.get("SENDGUARD_DISABLE") == "1":
        cfg["enabled"] = False
    return cfg

def jobs_dir():
    d = os.environ.get("SENDGUARD_JOBS_DIR") or load_config().get("jobs_dir")
    return Path(d) if d else state_dir() / "jobs"

class Block(Exception):
    def __init__(self, code, msg):
        super().__init__(msg); self.code = code; self.msg = msg

# ---------------------------------------------------------------- helpers
_EMOJI_RX = re.compile("[\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u23FF\u2460-\u27BF\u2900-\u297F\u2B00-\u2BFF\u3030\u303D\u3297\u3299\uFE00-\uFE0F\u200B-\u200F\u2060\u20E3\U000E0020-\U000E007F]")

def norm(text):
    """Normalise for duplicate comparison: NFKC, drop emoji/symbols/format chars, collapse whitespace, casefold."""
    t = unicodedata.normalize("NFKC", str(text or ""))
    t = _EMOJI_RX.sub("", t)
    t = "".join(c for c in t if unicodedata.category(c) not in ("So", "Sk", "Cf", "Mn", "Cs", "Co", "Cn"))
    return re.sub(r"\s+", " ", t).strip().casefold()

def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def now_iso():
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")

def _safe_key(job):
    job = str(job).strip().lstrip("#")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", job) or job in (".", ".."):
        raise ValueError(f"bad job id {job!r}")
    return job

def job_path(job):
    """Per-job folder. Ids derived from a page (no explicit job) start with 'page-' and live under _pages/."""
    job = _safe_key(job)
    if job.startswith("page-"):
        return jobs_dir() / "_pages" / job[5:]
    return jobs_dir() / job

def log_error(msg):
    try:
        with open(state_dir() / "errors.log", "a") as f:
            f.write(f"{now_iso()} {msg}\n")
    except Exception:
        pass

class FileLock:
    """flock on a sidecar lock file (survives the data file being replaced). Blocks up to timeout seconds."""
    def __init__(self, path, timeout=120):
        self.path, self.timeout, self.fd = str(path), timeout, None
    def __enter__(self):
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o666)
        t0 = time.time()
        while True:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return self
            except BlockingIOError:
                if time.time() - t0 > self.timeout:
                    os.close(self.fd); self.fd = None
                    raise Block("lock_timeout", f"could not get the send lock {self.path} within {self.timeout}s (another run is sending for this job); try again in a minute")
                time.sleep(0.1)
    def __exit__(self, *a):
        if self.fd is not None:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            finally:
                os.close(self.fd)
        return False

# ---------------------------------------------------------------- 1. claims
def _claim_file(job):
    return job_path(job) / "CLAIM"

def _read_claim(job):
    p = _claim_file(job)
    try:
        d = json.loads(p.read_text())
        return d if isinstance(d, dict) else None
    except FileNotFoundError:
        return None
    except Exception:
        return {"run": "?corrupt", "expires_at": 0, "corrupt": True}

def _pid_alive(pid):
    try:
        os.kill(int(pid), 0); return True
    except ProcessLookupError:
        return False
    except Exception:
        return True

def claim_status(job, run=None, now=None):
    """-> {"state": free|mine|other|expired, "claim": dict|None, "seconds_left": int}"""
    now = now or time.time()
    c = _read_claim(job)
    if not c:
        return {"state": "free", "claim": None, "seconds_left": 0}
    left = int(c.get("expires_at", 0) - now)
    dead = bool(c.get("pid_strict")) and c.get("host") == socket.gethostname() and c.get("pid") and not _pid_alive(c["pid"])
    if left <= 0 or dead:
        return {"state": "expired", "claim": c, "seconds_left": max(left, 0), "reason": "pid dead" if dead and left > 0 else "ttl passed"}
    if run is not None and str(c.get("run")) == str(run):
        return {"state": "mine", "claim": c, "seconds_left": left}
    return {"state": "other", "claim": c, "seconds_left": left}

def _write_claim_atomic(job, rec, replace=False):
    """tmp file holding the full JSON, then os.link() to CLAIM (atomic + fails if it exists), or os.replace() for takeover/renew."""
    d = job_path(job); d.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".CLAIM.", dir=str(d))
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(rec, f, indent=1); f.flush(); os.fsync(f.fileno())
        os.chmod(tmp, 0o664)
        target = _claim_file(job)
        if replace:
            os.replace(tmp, target)
        else:
            os.link(tmp, target)       # FileExistsError if another run got there first
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass

def claim_take(job, run, ttl=None, pid=None, note="", pid_strict=False):
    """Take (or renew) the claim. Returns (ok, status_dict). ok is False only when another LIVE run holds it."""
    run = str(run)
    ttl = int(ttl or load_config()["claim_ttl"])
    now = time.time()
    rec = {"job": str(job), "run": run, "pid": int(pid) if pid else os.getppid(), "pid_strict": bool(pid_strict), "host": socket.gethostname(),
           "taken_at": now, "taken_iso": now_iso(), "ttl": ttl, "expires_at": now + ttl, "note": note}
    with FileLock(job_path(job) / ".claim.lock", timeout=30):
        st = claim_status(job, run, now)
        if st["state"] == "other":
            return False, st
        if st["state"] == "mine":
            rec["taken_at"], rec["taken_iso"] = st["claim"].get("taken_at", now), st["claim"].get("taken_iso", rec["taken_iso"])
            rec["renewed_iso"] = now_iso()
            _write_claim_atomic(job, rec, replace=True)
            return True, {**claim_status(job, run), "action": "renewed"}
        if st["state"] == "expired":
            rec["took_over_from"] = {k: st["claim"].get(k) for k in ("run", "taken_iso", "expires_at")}
            _write_claim_atomic(job, rec, replace=True)
            return True, {**claim_status(job, run), "action": "took over a stale claim (" + st.get("reason", "") + ")"}
        try:
            _write_claim_atomic(job, rec)
        except FileExistsError:
            return False, claim_status(job, run)
        return True, {**claim_status(job, run), "action": "taken"}

def claim_release(job, run, force=False):
    with FileLock(job_path(job) / ".claim.lock", timeout=30):
        st = claim_status(job, run)
        if st["state"] == "free":
            return True, "no claim to release"
        if st["state"] == "other" and not force:
            return False, f"claim is held by run {st['claim'].get('run')} (not you); use --force only if that run is dead"
        try:
            os.unlink(_claim_file(job))
        except FileNotFoundError:
            pass
        return True, "released"

# ---------------------------------------------------------------- 2. ledger
def ledger_path(job):
    return job_path(job) / "sent_messages.jsonl"

def ledger_lock(job, timeout=120):
    return FileLock(job_path(job) / ".sent_messages.lock", timeout)

def ledger_read(job):
    out = []
    try:
        for l in ledger_path(job).read_text().splitlines():
            try:
                out.append(json.loads(l))
            except Exception:
                pass
    except FileNotFoundError:
        pass
    return out

def ledger_append(job, entry):
    """Call while holding ledger_lock."""
    p = ledger_path(job); p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n"); f.flush(); os.fsync(f.fileno())

def ledger_check(job, text, file_sha, step):
    """Return (code, message) for the first duplicate found in the ledger, else None."""
    nt = norm(text)
    for e in ledger_read(job):
        if e.get("status") not in ("sent", "clicked-unverified", "override"):
            continue
        when = e.get("iso", "?")
        if nt and norm(e.get("text", "")) == nt:
            return "dup_text", f"the same text was already sent for this job at {when} (step {e.get('step') or '-'}, run {e.get('run') or '-'})"
        if file_sha and e.get("image_sha256") == file_sha:
            return "dup_file", f"the same file (sha256 {file_sha[:12]}...) was already sent for this job at {when} (step {e.get('step') or '-'})"
        if step and e.get("step") and str(e["step"]) == str(step):
            return "dup_step", f"step '{step}' was already sent for this job at {when}"
    return None

# ---------------------------------------------------------------- 3. thread check (pure decision on the rows the page JS returns)
def _age_minutes(iso, now_ms):
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return (now_ms / 1000 - d.timestamp()) / 60.0
    except Exception:
        return None

def thread_check(rows, text, cfg=None, now_ms=None):
    """Return (code, message) if the thread already holds this message, else None.
    rows = [{mine: bool, text: str, att: int, iso: ISO datetime or None, age_min: optional minutes since posted}]."""
    cfg = cfg or load_config()
    nt = norm(text)
    if not nt or not rows:
        return None
    now_ms = now_ms or time.time() * 1000
    limit_min = float(cfg.get("recent_text_hours", RECENT_TEXT_HOURS)) * 60
    window = float(cfg.get("attach_window_min", RECENT_ATT_MIN))
    for r in reversed(rows):
        if norm(r.get("text", "")) != nt:
            continue
        age = r.get("age_min") if r.get("age_min") is not None else (_age_minutes(r["iso"], now_ms) if r.get("iso") else None)
        who = "us" if r.get("mine") else "the other side"
        if r.get("mine") and r.get("att") and age is not None and age <= window:
            return "thread_recent_attachment", f"an attachment from us with this same text was posted {age:.0f} min ago (thread row: '{r.get('text','')[:50]}')"
        if age is None or age <= limit_min:
            when = "a date I could not read" if age is None else (f"{age:.0f} min ago" if age < 120 else f"{age/60:.1f} h ago")
            return "thread_dup_text", f"this exact text is already in the conversation (posted by {who}, {when}): '{r.get('text','')[:60]}'"
    return None

# ---------------------------------------------------------------- page JS (shared by the CLI client and the daemon hook)
INFO_JS = r"""(() => {
  const REF = __REF__, WITH_THREAD = __THREAD__, CFG = __CFG__;
  const all = (sel) => { const out = []; if (!sel) return out; const roots = [document];
    while (roots.length) { const root = roots.pop();
      for (const e of root.querySelectorAll('*')) if (e.shadowRoot) roots.push(e.shadowRoot);
      let found = []; try { found = root.querySelectorAll(sel); } catch (e) {}
      for (const e of found) out.push(e); }
    return out; };
  const lab = e => (((e.getAttribute && e.getAttribute('aria-label')) || '') + ' ' + (e.innerText || e.value || e.textContent || '')).replace(/\s+/g, ' ').trim();
  const out = {url: location.href, now: Date.now()};
  const boxes = all(CFG.compose_selector).filter(b => { const r = b.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
  const val = b => (b.value !== undefined ? b.value : (b.innerText || ''));
  const box = boxes.find(b => val(b).trim()) || boxes[0];
  out.compose = !!box; out.text = box ? val(box) : '';
  out.chips = all(CFG.attachment_selector).map(e => (e.innerText || '').trim()).filter(Boolean);
  out.thumbs = all("img[src^='blob:'], img[src^='data:']").length;
  out.label = REF; out.found = false;
  if (/^\d+$/.test(REF)) { const el = all('[data-bb="' + REF + '"]')[0]; if (el) { out.found = true; out.label = lab(el); out.type = el.type || ''; } }
  else out.found = true;
  if (WITH_THREAD && CFG.message_selector) {
    const rows = [];
    for (const m of all(CFG.message_selector)) {
      const text = (m.innerText || '').trim();
      const t = CFG.time_selector ? (m.querySelector(CFG.time_selector) || (m.closest && m.closest('*:has(' + CFG.time_selector + ')') || m).querySelector(CFG.time_selector)) : null;
      rows.push({mine: !!(CFG.mine_selector && m.closest(CFG.mine_selector)), text,
                 att: [...m.querySelectorAll('img')].length, iso: t ? (t.getAttribute('datetime') || null) : null});
    }
    out.rows = rows.slice(-40); out.nrows = rows.length;
  }
  return out;
})()"""

def info_js(ref, thread=True, cfg=None):
    cfg = cfg or load_config()
    page_cfg = {k: cfg.get(k, "") for k in ("compose_selector", "message_selector", "mine_selector", "attachment_selector", "time_selector")}
    return (INFO_JS.replace("__REF__", json.dumps(str(ref))).replace("__THREAD__", "true" if thread else "false")
            .replace("__CFG__", json.dumps(page_cfg)))

# ---------------------------------------------------------------- 4. the guard around a Send click
def _attach_log():
    return state_dir() / "attach.jsonl"

def note_attach(session, job, path):
    """Called after a successful upload: remember file -> sha256 so the Send click can put it in the ledger."""
    try:
        p = Path(path)
        rec = {"ts": time.time(), "session": session, "job": str(job or ""), "path": str(p), "name": p.name, "sha256": sha256_file(p)}
        with open(_attach_log(), "a") as f:
            f.write(json.dumps(rec) + "\n")
        lines = _attach_log().read_text().splitlines()
        if len(lines) > 300:
            tmp = str(_attach_log()) + ".tmp"
            Path(tmp).write_text("\n".join(lines[-150:]) + "\n"); os.replace(tmp, _attach_log())
    except Exception as e:
        log_error(f"note_attach failed: {e}")

def find_attach(chips, job, session, window_min=15):
    """Best match for the attachment names in the draft -> {'name','path','sha256'} or None. With no names, the newest upload of this session."""
    try:
        recs = [json.loads(l) for l in _attach_log().read_text().splitlines()[-200:] if l.strip()]
    except Exception:
        return None
    for r in reversed(recs):
        if not (not r.get("job") or not job or str(r["job"]) == str(job)) or not Path(r["path"]).exists():
            continue
        if chips:
            if r.get("name") in chips:
                return r
        elif r.get("session") == session and time.time() - r.get("ts", 0) <= window_min * 60:
            return r
    return None

def job_from_url(url, cfg=None):
    rx = (cfg or load_config()).get("job_url_regex") or ""
    if not rx:
        return ""
    try:
        m = re.search(rx, url or "")
        return (m.group(1) if m and m.groups() else (m.group(0) if m else "")) or ""
    except re.error:
        return ""

class Ctx:
    """What the caller passed: job, run, step, allow_repeat, session, source."""
    def __init__(self, job=None, run=None, step=None, allow_repeat=False, session="", source="cli"):
        self.job = str(job).lstrip("#") if job not in (None, "", True) else (os.environ.get("SENDGUARD_JOB") or None)
        self.run = str(run) if run not in (None, "", True) else (os.environ.get("SENDGUARD_RUN") or os.environ.get("BOXBROWSE_RUN") or None)
        self.step = str(step) if step not in (None, "", True) else (os.environ.get("SENDGUARD_STEP") or None)
        self.allow_repeat = bool(allow_repeat) or os.environ.get("SENDGUARD_ALLOW_REPEAT") == "1"
        self.session, self.source = session, source

def is_send_target(info, cfg=None):
    """Is this click a Send? Only when a compose box holds a draft (text or attachment) and the target reads like 'Send'."""
    if not info.get("compose"):
        return False
    if not (str(info.get("text", "")).strip() or info.get("chips") or info.get("thumbs")):
        return False
    if info.get("found"):
        rx = (cfg or load_config()).get("send_label_regex") or DEFAULTS["send_label_regex"]
        return bool(re.search(rx, info.get("label") or "", re.I)) or info.get("type") == "submit"
    return True        # ref not resolvable (stale stamp): be careful, treat as a send while a draft is open

def _key(ctx, info, cfg):
    job = ctx.job or job_from_url(info.get("url"), cfg)
    if job:
        try:
            return _safe_key(job), "job"
        except ValueError:
            pass
    u = re.sub(r"[?#].*", "", info.get("url") or "unknown")
    return "page-" + hashlib.sha1(u.encode()).hexdigest()[:10], "page"

def _block_log(key, code, msg, ctx, info):
    try:
        with open(state_dir() / "blocks.jsonl", "a") as f:
            f.write(json.dumps({"iso": now_iso(), "key": key, "code": code, "msg": msg, "run": ctx.run, "session": ctx.session, "text": (info.get("text") or "")[:120]}, ensure_ascii=False) + "\n")
    except Exception:
        pass

def guard_send(ctx, ref, evaluate, do_click, is_ok, info0=None):
    """Run a Send click under the guard.  evaluate(js)->value; do_click()->result; is_ok(result)->bool.
    Raises Block to refuse; returns the click result otherwise.  Internal errors fail open (the caller handles them)."""
    cfg = load_config()
    info0 = info0 or evaluate(info_js(ref, thread=False, cfg=cfg))
    key, kind = _key(ctx, info0, cfg)
    keyed_by_job = (kind == "job")
    notes = []
    lock = ledger_lock(key)
    lock.__enter__()
    try:
        # --- claim ---
        run = ctx.run
        if keyed_by_job:
            st = claim_status(key, run)
            if st["state"] == "other":
                c = st["claim"]
                raise Block("claim_held", f"job {key} is claimed by run '{c.get('run')}' (taken {c.get('taken_iso')}, {st['seconds_left']//60} min left). Only that run may send for this job. "
                                          f"If it is dead, wait for the claim to expire or ask the owner.")
            if st["state"] in ("free", "expired"):
                if run:
                    ok, st2 = claim_take(key, run, note=f"auto-taken by sendguard ({ctx.source})")
                    if not ok:
                        c = st2["claim"] or {}
                        raise Block("claim_held", f"job {key} was just claimed by run '{c.get('run')}'. Skip it.")
                    notes.append("claim auto-taken for run " + str(run))
                elif cfg.get("require_claim"):
                    raise Block("claim_required", f"take the job claim first: python3 bin/job_claim.py take {key} --run <your run id>   (then pass --run <id> or export SENDGUARD_RUN)")
                else:
                    notes.append("WARNING: no run id and no claim for this job (legacy mode); take one: job_claim.py take " + key + " --run <id>")
            elif st["state"] == "mine":
                claim_take(key, run)            # renew
        # --- fresh read of everything, right before the click ---
        info = evaluate(info_js(ref, thread=True, cfg=cfg))
        if not is_send_target(info, cfg):
            return do_click()                   # nothing to guard (draft vanished / not a Send)
        text = info.get("text") or ""
        chips = info.get("chips") or []
        att = find_attach(chips, key if keyed_by_job else None, ctx.session, float(cfg.get("attach_window_min", RECENT_ATT_MIN))) if (chips or info.get("thumbs")) else None
        sha = att["sha256"] if att else ""
        fname = (att or {}).get("name") or (chips[0] if chips else "")
        if (chips or info.get("thumbs")) and not att:
            notes.append(f"note: the attachment '{fname}' was not added through 'upload', so no file hash (text/step/thread checks still apply)")
        if ctx.allow_repeat:
            notes.append("OVERRIDE: --allow-repeat given, duplicate checks skipped")
        else:
            hit = ledger_check(key, text, sha, ctx.step)
            if hit:
                raise Block(*hit)
            hit = thread_check(info.get("rows") or [], text, cfg, info.get("now"))
            if hit:
                raise Block(*hit)
            if cfg.get("message_selector") and (info.get("nrows") or 0) == 0:
                notes.append("note: could not read any messages from the thread (not loaded or collapsed?); ledger check only")
        # --- send ---
        res = do_click()
        try:        # everything after the click is bookkeeping: it must never raise (the message is already out)
            if bool(is_ok(res)):
                status = "override" if ctx.allow_repeat else "sent"
                try:   # the compose box normally empties once the message is posted
                    for _ in range(10):
                        time.sleep(0.25)
                        after = evaluate(info_js(ref, thread=False, cfg=cfg))
                        if not str(after.get("text", "")).strip() and not after.get("chips"):
                            break
                    else:
                        status = "clicked-unverified"
                        notes.append("note: the compose box still has text after the click; logged as clicked-unverified (check the thread; --allow-repeat if it really did not send)")
                except Exception:
                    status = "clicked-unverified"
                ledger_append(key, {"ts": time.time(), "iso": now_iso(), "status": status, "key": key, "run": ctx.run, "session": ctx.session, "step": ctx.step,
                                    "text": text, "image_sha256": sha, "image_name": fname, "image_path": (att or {}).get("path", ""), "url": info.get("url"), "source": ctx.source})
        except Exception as e:
            log_error(f"post-send bookkeeping failed for {key}: {type(e).__name__}: {e}")
            notes.append(f"WARNING: the send went out but the ledger write failed ({e}); record it by hand")
        return res
    except Block as b:
        _block_log(key, b.code, b.msg, ctx, info0)
        raise
    finally:
        for n in notes:
            print("SENDGUARD " + n, file=sys.stderr)
        lock.__exit__(None, None, None)

def server_click(sess, args, opts, fn):
    """Daemon-side hook (HTTP / MCP callers that never go through cli.py). cli.py sets opts['sg_checked'] so this runs once."""
    from .core import ActionError
    cfg = load_config()
    if not cfg.get("enabled", True) or opts.get("sg_checked"):
        return fn(args, opts)
    ref = " ".join(args)
    ev = lambda js: sess.page.evaluate(js)
    try:
        info0 = ev(info_js(ref, thread=False, cfg=cfg))
        if not is_send_target(info0, cfg):
            return fn(args, opts)
    except Exception as e:
        log_error(f"server_click precheck failed (failing open): {e}")
        return fn(args, opts)
    ctx = Ctx(opts.get("job"), opts.get("run"), opts.get("step"), opts.get("allow_repeat"), session="daemon", source="daemon")
    try:
        return guard_send(ctx, ref, ev, lambda: fn(args, opts), lambda r: True, info0=info0)
    except Block as b:
        raise ActionError(f"SENDGUARD BLOCKED ({b.code}): {b.msg}")
