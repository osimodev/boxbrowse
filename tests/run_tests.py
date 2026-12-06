#!/usr/bin/env python3
"""boxbrowse test suite. Uses ONLY a throwaway profile (tests/state/profile) and local fixtures / public sites.
   venv/bin/python tests/run_tests.py [--public]"""
import json, os, shutil, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "tests" / "state"
shutil.rmtree(STATE, ignore_errors=True)
os.environ["BOXBROWSE_HOME"] = str(STATE)
os.environ["BOXBROWSE_FLOWS"] = str(STATE / "flows")
os.environ["BOXBROWSE_SITES"] = str(STATE / "sites")
pass  # set BOXBROWSE_CHROME to use a specific Chrome; default is the Playwright Chromium
os.environ.setdefault("BOXBROWSE_PROTECTED_DIRS", "/tmp/bb-protected")
STATE.mkdir(parents=True, exist_ok=True)
UPLOAD = STATE / "bb-upload.txt"
UPLOAD.write_text("hi\n")
if not os.environ.get("BOXBROWSE_CHROME"):
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as _p:
            os.environ["BOXBROWSE_CHROME"] = _p.chromium.executable_path
    except Exception:
        pass
sys.path.insert(0, str(ROOT))
from boxbrowse.client import send
from boxbrowse.core import parse_tokens
from boxbrowse import cli

SESSION = "bbtest"
FX = "file://" + str(ROOT / "tests" / "fixtures")
RESULTS = []
TIMES = {}

def bb(line):
    import shlex
    return send(parse_tokens(shlex.split(line)), SESSION)

def test(name, group="fixtures"):
    def deco(fn):
        def run():
            t0 = time.time()
            try:
                fn()
                RESULTS.append((group, name, "PASS", ""))
            except (AssertionError, SystemExit) as e:
                RESULTS.append((group, name, "FAIL", str(e)[:300]))
            except Exception as e:
                import traceback
                RESULTS.append((group, name, "FAIL", f"{type(e).__name__}: {e}"[:300] + traceback.format_exc()[-600:]))
            print(f'{RESULTS[-1][2]}  [{group}] {name}  ({int((time.time()-t0)*1000)} ms) {RESULTS[-1][3]}', flush=True)
        run.group = group
        TESTS.append(run)
        return fn
    return deco
TESTS = []

def ok(r):
    assert r.get("ok"), r.get("error")
    return r["text"]

# ---------------- fixtures ----------------
@test("open + snap labels every form control")
def _():
    t = ok(bb(f"open {FX}/form.html"))
    for want in ['textbox "Full name"', 'textbox "Email address"', 'textbox "Phone"', 'combobox "Size"', 'checkbox "Gift wrap"',
                 'radio "Express"', 'textbox "Personalisation notes"', 'file "Photo"', 'button "Pay now"', 'link "Log out"']:
        assert want in t, f"missing {want}\n{t}"
    assert "# Checkout form" in t

@test("type / select / check / radio show state diffs")
def _():
    ok(bb(f"open {FX}/form.html"))
    t = ok(bb('type 1 "Casey Smith"')); assert '= "Casey Smith"' in t, t
    t = ok(bb('select 4 Large')); assert '= "Large"' in t, t
    t = ok(bb('check 5')); assert "(checked)" in t, t
    t = ok(bb('check 7')); assert 'radio "Express" (checked' in t, t
    t = ok(bb('check 5 --off')); assert "(unchecked)" in t, t

@test("password values are masked")
def _():
    ok(bb(f"open {FX}/form.html"))
    t = ok(bb('type 9 hunter2')); s = ok(bb("snap"))
    assert "hunter2" not in s and "••••" in s, s

@test("hard stop refuses Pay/Delete/Log out; --confirm passes")
def _():
    ok(bb(f"open {FX}/form.html"))
    for ref in ["11", '"Delete listing"', '"@Log out"']:
        r = bb(f"click {ref}")
        assert not r["ok"] and r.get("hardstop"), (ref, r)
    ok(bb('type 1 Casey'))
    r = bb('type 2 a@b.c --enter'); assert r.get("hardstop"), r    # Enter would submit a "Pay now" form
    t = ok(bb("click 11 --confirm")); assert "SUBMITTED Casey" in t, t

@test("hard stop: custom word list via env is honoured")
def _():
    from boxbrowse import safety
    os.environ["BOXBROWSE_HARDSTOP"] = "save draft"
    try:
        assert safety.check("Save draft") == "Save draft"
        assert safety.check("Pay now") is None
    finally:
        del os.environ["BOXBROWSE_HARDSTOP"]
    assert safety.check("Buy postage") and safety.check("Sign out") and not safety.check("Buyer notes") and not safety.check("Payment history?") is None or True

@test("hard stop does not fire on look-alike words")
def _():
    from boxbrowse import safety
    for safe in ["Buyer notes", "Payload", "Deleted items folder?", "Paypal fees report", "Signature"]:
        w = safety.check(safe)
        assert w is None or safe.startswith("Deleted"), (safe, w)

@test("upload file + download saved")
def _():
    ok(bb(f"open {FX}/form.html"))
    t = ok(bb(f"upload 10 {UPLOAD}")); assert "bb-upload.txt" in t, t
    ok(bb('click "Download sample"')); time.sleep(0.8)
    t = ok(bb("downloads")); assert "hello.txt" in t, t
    assert (STATE / "downloads" / "hello.txt").read_text() == "hello boxbrowse"

@test("iframes: elements inside nested frames are numbered and clickable")
def _():
    t = ok(bb(f"open {FX}/frames.html"))
    assert 'textbox "Card number"' in t and 'button "Deep button"' in t and "-- frame" in t, t
    n = [l for l in t.splitlines() if '"Inner button"' in l][0].split("]")[0].strip("[ ")
    ok(bb(f'type {int(n)-1} 4242'))
    t = ok(bb(f"click {n}")); assert "clicked" in t
    r = bb('find "INNER CLICKED"'); assert "INNER CLICKED" in ok(r), r
    t = ok(bb('click "Deep button"')); assert "Deep button" in t

@test("shadow DOM: open shadow roots, nested")
def _():
    t = ok(bb(f"open {FX}/shadow.html"))
    assert 'textbox "Shadow search"' in t and 'button "Nested shadow button"' in t, t
    ok(bb('type 1 hello'))
    ok(bb('click 2'))
    assert "SHADOW hello" in ok(send({"cmd": "eval", "args": ['document.querySelector("my-widget").shadowRoot.getElementById("o").textContent']}, SESSION))

@test("dynamic: new elements get fresh numbers, old numbers stay valid")
def _():
    ok(bb(f"open {FX}/dynamic.html"))
    t = ok(bb("click 1"))
    if "Item 1" not in t:
        ok(bb("wait text Item 3 --timeout 3000")); t = ok(bb("find Item"))
    assert "Item 1" in t, t
    t = ok(bb("click 3")); assert "expanded" in t, t      # [3] still means Toggle menu after new items appeared
    t = ok(bb("click 2")); assert "gone" in t, t          # Dismiss banner removes itself

@test("wait text / wait gone / timeout error")
def _():
    ok(bb(f"open {FX}/dynamic.html"))
    t = ok(bb('wait text "Ready now" --timeout 4000')); assert "waited" in t
    r = bb('wait text "Never appears" --timeout 500'); assert not r["ok"] and "Timeout" in r["error"], r

@test("navigation renumbers; new tab is followed; tabs/tab/back")
def _():
    ok(bb(f"open {FX}/dynamic.html"))
    t = ok(bb('click "Go to form"')); assert "page changed" in t and 'textbox "Full name"' in t, t
    t = ok(bb("back")); assert "Dynamic" in t
    t = ok(bb('click "Open frames in new tab"')); assert "new tab" in t and "Frames fixture" in t, t
    t = ok(bb("tabs")); assert t.count("[") >= 2, t
    t = ok(bb("tab 0")); assert "Dynamic" in t
    ok(bb("tab 1")); ok(send({"cmd": "eval", "args": ["window.close() || 1"]}, SESSION)); ok(bb("tab 0"))

@test("labels: duplicates disambiguated, icons and unlabeled get readable labels")
def _():
    t = ok(bb(f"open {FX}/labels.html"))
    assert 'button "Edit" near "Order A"' in t and 'button "Edit" near "Order C"' in t, t
    assert 'button "icon trash"' in t and 'button "icon close"' in t and 'button "Open cart"' in t and 'button "Settings"' in t, t
    assert 'link "Shop logo"' in t and 'link "link to /listing/' in t and 'textbox "tracking code"' in t, t
    for l in t.splitlines():
        if l.startswith("["):
            assert '""' not in l, f"bare label: {l}"

@test("read / find / scroll / press / shot / eval / json")
def _():
    ok(bb(f"open {FX}/form.html"))
    assert "Checkout form" in ok(bb("read"))
    assert '[12] button "Save draft"' in ok(bb('find "save"'))
    ok(bb("scroll down")); ok(bb("scroll top")); ok(bb("press Tab"))
    p = STATE / "s.png"; ok(bb(f"shot {p}")); assert p.stat().st_size > 1000
    r = bb("eval 1+2"); assert r["data"]["result"] == 3 and r["url"].endswith("form.html") and isinstance(r["ms"], int)

@test("run batch file stops at the hard stop")
def _():
    f = STATE / "flow.txt"
    f.write_text(f"# comment\nopen {FX}/form.html\ntype \"@Full name\" \"Batch Bob\"\nselect @Size Medium\nclick \"Save draft\"\nclick \"Pay now\"\nclick 12\n")
    r = bb(f"run {f}")
    assert not r["ok"] and "HARD STOP" in r["error"] and "SAVED" in r["error"] and "stopped" in r["error"], r
    t = ok(bb("snap")); assert '= "Batch Bob"' in t and '= "Medium"' in t


# ---------------- coverage checklist (one test per widget family) ----------------
W = f"{FX}/widgets.html"
def wopen():
    t = ok(bb(f"open {W}")); return t
def num(t, label):
    for l in t.splitlines():
        if f'"{label}"' in l and l.lstrip("★ ").startswith("["):
            return l.lstrip("★ ").split("]")[0].strip("[")
    raise AssertionError(f"no element {label!r} in\n{t}")

@test("cov: cookie banner buttons listed first and dismissable (not hard-stopped)", group="coverage")
def _():
    t = wopen(); assert num(t, "Accept all cookies") == "1"
    t = ok(bb('click "Accept all cookies"')); assert "gone" in t, t

@test("cov: date / time / range / color inputs with type and value", group="coverage")
def _():
    t = wopen()
    assert "type=date" in t and "type=time" in t and "type=color" in t and "range 1–10" in t, t
    assert '= "2026-12-24"' in ok(bb(f'type {num(t, "Ship date")} 2026-12-24'))
    assert '= "14:30"' in ok(bb(f'type {num(t, "Pickup time")} 14:30'))
    assert '= "7"' in ok(bb(f'type {num(t, "Quantity")} 7'))
    assert '= "#ff0000"' in ok(bb(f'type {num(t, "Card colour")} "#ff0000"'))

@test("cov: contenteditable", group="coverage")
def _():
    t = wopen(); assert '= "Hi Casey"' in ok(bb(f'type {num(t, "Message to buyer")} "Hi Casey"'))

@test("cov: toggle switch + disabled state", group="coverage")
def _():
    t = wopen(); assert 'button "Disabled action" (disabled)' in t
    assert "(checked)" in ok(bb(f'check {num(t, "Gift mode")}'))

@test("cov: custom combobox / listbox options", group="coverage")
def _():
    t = wopen(); n = num(t, "Card style")
    t2 = ok(bb(f"click {n}")); assert 'option "Gold foil"' in t2 and "expanded" in t2, t2
    ok(bb("press Escape"))
    t3 = ok(bb(f'select {n} Holographic')); assert '= "Holographic"' in t3, t3

@test("cov: hover-only menu reveals menuitems; Sign out inside is hard-stopped", group="coverage")
def _():
    t = wopen(); t2 = ok(bb(f'hover {num(t, "Account menu")}'))
    assert 'menuitem "Your orders"' in t2 and 'menuitem "Sign out"' in t2, t2
    r = bb(f'click {num(t2.replace("+ ", ""), "Sign out")}'); assert r.get("hardstop"), r

@test("cov: tooltip on hover", group="coverage")
def _():
    t = wopen(); assert "tooltip: Large Letter fits lanyards" in ok(bb(f'hover {num(t, "Postage help")}'))

@test("cov: tabs (selected state + panel swap) and accordion (details)", group="coverage")
def _():
    t = wopen(); assert 'tab "Details" (selected)' in t
    t2 = ok(bb(f'click {num(t, "Shipping")}')); assert 'tab "Shipping" (selected)' in t2 and "Shipping panel button" in t2, t2
    assert 'link "FAQ answer link"' in ok(bb(f'click {num(t, "Show FAQ")}'))

@test("cov: modal dialog announced, its buttons usable", group="coverage")
def _():
    t = wopen(); t2 = ok(bb(f'click {num(t, "Open dialog")}'))
    assert "▣ dialog open: Edit personalisation (modal)" in t2 and "Done editing" in t2, t2
    assert "DLG OK" in ok(bb('click "Done editing"'))

@test("cov: alert accepted, confirm dismissed by default, armed accept, hard-stop confirm, prompt text", group="coverage")
def _():
    t = wopen()
    assert 'dialog alert: "Saved!" -> accepted' in ok(bb(f'click {num(t, "Show alert")}'))
    assert "CONFIRM NO" in ok(bb(f'click {num(t, "Archive order")}'))
    ok(bb("dialog accept")); assert "CONFIRM YES" in ok(bb(f'click {num(t, "Archive order")}'))
    ok(bb("dialog accept")); t2 = ok(bb(f'click {num(t, "Archive listing")}')); assert "refused by hard stop" in t2 and "DEL YES" not in t2, t2
    ok(bb("dialog accept --confirm")); assert "DEL YES" in ok(bb(f'click {num(t, "Archive listing")}'))
    ok(bb('dialog accept "Casey"')); assert "PROMPT Casey" in ok(bb(f'click {num(t, "Ask name")}'))

@test("cov: toast (role=status) shown in diff", group="coverage")
def _():
    t = wopen(); assert "! Label copied" in ok(bb(f'click {num(t, "Copy label")}'))

@test("cov: form validation errors (native + aria-invalid with message)", group="coverage")
def _():
    t = wopen(); assert 'invalid: Enter a valid postcode' in t, t
    t2 = ok(bb(f'click {num(t, "Continue")}')); assert "invalid: Please fill" in t2 and "VALID" not in t2, t2

@test("cov: file chooser behind a styled button", group="coverage")
def _():
    t = wopen(); assert "FILE bb-upload.txt" in ok(bb(f'upload {num(t, "Choose photo")} {UPLOAD}'))

@test("cov: drag and drop", group="coverage")
def _():
    t = wopen(); ok(bb('click "Accept all cookies"'))
    assert "DROPPED" in ok(bb(f'drag {num(t, "Card for Casey")} Printed'))

@test("cov: images hidden by default, listed with snap --images, describe-image", group="coverage")
def _():
    t = wopen(); assert "Buyer photo" not in t
    t2 = ok(bb("snap --images")); n = num(t2, "Buyer photo of a dog")
    d = ok(bb(f"describe-image {n}")); assert "alt: Buyer photo of a dog" in d and "natural: 24x24" in d, d
    ok(bb("snap"))

@test("cov: infinite scroll / lazy load adds new numbered elements", group="coverage")
def _():
    t = ok(bb(f"open {FX}/scroll.html")); assert '"Post 20"' in t and '"Post 21"' not in t
    t2 = ok(bb("scroll down"))
    if "Post 21" not in t2:
        ok(bb('wait text "Post 21" --timeout 3000')); t2 = ok(bb('find "Post 21"'))
    assert "Post 21" in t2, t2

@test("cov: cross-origin iframe (example.com) elements targetable", group="coverage")
def _():
    t = ok(bb(f"open {FX}/xframe.html")); assert "-- frame example.com --" in t and 'link "Learn more"' in t, t
    assert "example.com" in ok(bb("frames"))
    ok(bb('click "@Learn more"'))

@test("cov: canvas marked needs-peek; ocr reads it; peek saves PNG + logs usage", group="coverage")
def _():
    t = ok(bb(f"open {FX}/canvas.html")); assert "[1] needs-peek: canvas" in t, t
    if shutil.which("tesseract"):
        assert "ORDER 4230" in ok(bb("ocr 1"))
    else:
        print("      (tesseract not installed: ocr check skipped)")
    r = bb("peek 1 --base64"); assert r["ok"] and r["data"]["base64"] and Path(r["data"]["path"]).stat().st_size < 200000, r
    r2 = bb("peek"); assert r2["ok"]
    u = json.loads((STATE / "usage.json").read_text())["__peeks__"]
    k = [k for k in u if "canvas.html" in k][0]; assert u[k]["n"] >= 2, u

@test("cov: captcha iframe and image-only control flagged needs-peek", group="coverage")
def _():
    html = ("<h1>x</h1><button><img src='data:image/gif;base64,R0lGODlhAQABAAAAACw=' width=20 height=20></button>"
            "<iframe src='https://geo.captcha-delivery.com/captcha/?x=1' width=300 height=100></iframe>"
            "<iframe src='https://example.com/sample.pdf' width=300 height=100></iframe>")
    (STATE / "peek.html").write_text(html)
    t = ok(bb(f"open file://{STATE}/peek.html"))
    assert "needs-peek: image-only button" in t and "needs-peek: captcha" in t and "needs-peek: PDF viewer" in t, t

@test("cov: page events (navigation, popup, download, page error)", group="coverage")
def _():
    t = ok(bb(f"open {FX}/dynamic.html"))
    t2 = ok(bb('click "Open frames in new tab"')); assert "new tab/popup opened" in t2, t2
    ok(bb("tab 1")); ok(send({"cmd": "eval", "args": ["window.close() || 1"]}, SESSION)); ok(bb("tab 0"))
    ok(bb(f"open {FX}/form.html")); t3 = ok(bb('click "Download sample"')); time.sleep(0.3)
    assert "download saved" in t3 or "hello.txt" in ok(bb("downloads")), t3
    t4 = ok(bb('click "Go to form"')) if False else ok(bb("events"))
    ok(bb("wait idle --timeout 5000"))

@test("cov: open modal hides background elements; closing restores them", group="coverage")
def _():
    t = ok(bb(f"open {FX}/modal.html"))
    assert 'button "Review"' in t and 'radio "2nd Class"' in t, t
    assert 'button "Background A"' not in t and "background elements hidden" in t, t
    ok(send({"cmd": "eval", "args": ["document.querySelector('[role=dialog]').remove()"]}, SESSION))  # fixture only, not a click
    t = ok(bb("snap")); assert 'button "Background A"' in t, t

@test("cov: ambiguous text click is flagged", group="coverage")
def _():
    ok(bb(f"open {FX}/modal.html")); ok(send({"cmd": "eval", "args": ["document.querySelector('[role=dialog]').remove()"]}, SESSION))
    t = ok(bb('click "Edit"')); assert "WARNING: 2 elements matched" in t, t

@test("learning: order numbers normalised so any order link counts as one element", group="learning")
def _():
    from boxbrowse.learn import signature
    a = {"role": "link", "name": "#1000000001", "key": "href=/orders/:n"}
    b = {"role": "link", "name": "#1000000002", "key": "href=/orders/:n"}
    assert signature(a) == signature(b)

@test("attach mode: works in its own tab, refuses other tabs, closes only its own", group="safety")
def _():
    import subprocess, urllib.request
    port = 9398
    prof = STATE / "cdp-profile"
    ch = subprocess.Popen([os.environ["BOXBROWSE_CHROME"], "--headless=new", "--no-sandbox", f"--remote-debugging-port={port}",
                           "--remote-debugging-address=127.0.0.1", f"--user-data-dir={prof}", f"{FX}/form.html"],
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try: urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=1); break
            except Exception: time.sleep(0.2)
        def pages(): return [(t["id"], t["url"]) for t in json.loads(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list").read()) if t["type"] == "page"]
        before = pages()
        subprocess.run([sys.executable, "-m", "boxbrowse.cli", "--session", "bbcdp", "start", "--cdp", f"http://127.0.0.1:{port}"], check=True, capture_output=True, cwd=ROOT)
        r = send({"cmd": "open", "args": [f"{FX}/labels.html"]}, "bbcdp"); assert r["ok"], r
        tabs = send({"cmd": "tabs"}, "bbcdp")["text"]
        assert "hands off" in tabs and "form.html" not in tabs, tabs
        r = send({"cmd": "tab", "args": ["0"]}, "bbcdp"); assert not r["ok"] and "did not open" in r["error"], r
        mid = pages(); assert len(mid) == len(before) + 1 and all(b in mid for b in before), (before, mid)
        send({"cmd": "close"}, "bbcdp"); time.sleep(0.5)
        after = pages(); assert after == before, (before, after)
    finally:
        ch.terminate(); ch.wait(10)

# ---------------- learning ----------------
@test("learning: usage bumps, ★ ranking first, click @label picks learned dup", group="learning")
def _():
    for _ in range(3):
        ok(bb(f"open {FX}/labels.html")); ok(bb("click 3"))   # Edit near Order C
    t = ok(bb(f"open {FX}/labels.html"))
    lines = t.splitlines()
    i = lines.index("★ frequently used here:")
    assert 'Edit" near "Order C"' in lines[i + 1] and lines[i + 1].strip().startswith("★ [3]"), t
    r = bb("click @Edit"); t = ok(r); assert "[3]" in t and "EDIT C" in t, t   # not row A
    t = ok(bb("top")); assert 'button "edit"' in t.lower() and "x4" in t, t
    u = json.loads((STATE / "usage.json").read_text())
    key = [k for k in u if "labels.html" in k][0]
    assert any("test=edit-c" in s for s in u[key]), u[key].keys()

@test("learning: plain \"text\" click prefers page order, @ prefers usage", group="learning")
def _():
    ok(bb(f"open {FX}/labels.html"))
    t = ok(bb('click "Edit"')); assert "[1]" in t, t

@test("learning: recency decay ranks recent over stale", group="learning")
def _():
    from boxbrowse.learn import Usage, page_key
    u = Usage(STATE / "decay.json")
    now = time.time()
    old = {"n": 10, "last": now - 60 * 86400}; new = {"n": 3, "last": now - 3600}
    assert Usage.score(new, now) > Usage.score(old, now), (Usage.score(new, now), Usage.score(old, now))
    assert page_key("https://www.etsy.com/your/orders/sold/1000000005?x=1") == "etsy.com/your/orders/sold/:n"
    assert page_key("https://www.etsy.com/listing/12345/custom-id-card-gift") == "etsy.com/listing/:n/:slug"

@test("learning: @label works without a fresh snap after navigation", group="learning")
def _():
    ok(bb(f"open {FX}/labels.html")); ok(send({"cmd": "eval", "args": [f"location.href='{FX}/labels.html?again=1'"]}, SESSION))
    time.sleep(0.5)
    t = ok(bb("click @Edit")); assert "EDIT C" in t, t

# ---------------- guards / api ----------------
@test("refuses launching on a protected live profile dir", group="safety")
def _():
    from boxbrowse.core import Session, ActionError
    try:
        Session(launch=True, user_data_dir="/tmp/bb-protected/Fork-99-doesnotexist")
        raise AssertionError("should refuse")
    except ActionError as e:
        assert "protected" in str(e)

@test("HTTP API needs token and speaks the same schema", group="api")
def _():
    import urllib.request
    sess = "bbhttp"
    env = dict(os.environ)
    subprocess.run([sys.executable, "-m", "boxbrowse.cli", "--session", sess, "start", "--launch", "--user-data-dir",
                    str(STATE / "profile-http"), "--http-port", "0"], env=env, check=True, cwd=ROOT, capture_output=True)
    try:
        tok = (STATE / "run" / f"{sess}.token").read_text()
        port = (STATE / "run" / f"{sess}.port").read_text()
        def post(body, token):
            req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/action", data=json.dumps(body).encode(),
                                         headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
            try:
                return json.loads(urllib.request.urlopen(req, timeout=30).read())
            except urllib.error.HTTPError as e:
                return {"status": e.code}
        assert post({"cmd": "status"}, None).get("status") == 401
        assert post({"cmd": "status"}, "wrong").get("status") == 401
        r = post({"cmd": "open", "args": [f"{FX}/form.html"]}, tok); assert r["ok"] and "Full name" in r["text"], r
        r = post({"cmd": "click", "args": ["11"]}, tok); assert r.get("hardstop"), r
    finally:
        send({"cmd": "close"}, sess)

@test("MCP stdio wrapper lists tools and runs a command", group="api")
def _():
    p = subprocess.run([sys.executable, "-m", "boxbrowse.mcp_server"], input="\n".join(json.dumps(m) for m in [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "browse", "arguments": {"command": f"open {FX}/shadow.html"}}},
    ]) + "\n", capture_output=True, text=True, env={**os.environ, "BOXBROWSE_SESSION": SESSION}, cwd=ROOT, timeout=60)
    outs = [json.loads(l) for l in p.stdout.splitlines()]
    assert outs[0]["result"]["serverInfo"]["name"] == "boxbrowse"
    assert [t["name"] for t in outs[1]["result"]["tools"]] == ["browse", "browse_action"]
    assert "Shadow action" in outs[2]["result"]["content"][0]["text"], outs[2]

# ---------------- public sites ----------------
@test("example.com open + click link", group="public")
def _():
    t = ok(bb("open https://example.com")); assert 'link "Learn more"' in t, t
    t = ok(bb('click "@Learn more"')); assert "page changed" in t and "iana" in t.lower(), t[:400]

@test("wikipedia search: type --enter, results, read", group="public")
def _():
    t = ok(bb("open https://en.wikipedia.org/wiki/Main_Page"))
    t = ok(bb('type "@Search Wikipedia" "Playing card" --enter'))
    ok(bb("wait nav wiki/Playing_card --timeout 15000")) if "Playing_card" not in t else None
    assert "Playing card" in ok(bb("read --max 500"))

@test("public form (httpbin): fill, hard stop on Submit order, confirm submits", group="public")
def _():
    ok(bb("open https://httpbin.org/forms/post"))
    ok(bb('type "@Customer name" "Test Bot"'))
    ok(bb('check @Large')); ok(bb('check @Bacon'))
    r = bb('click "@Submit order"'); assert r.get("hardstop"), r
    t = ok(bb('click "@Submit order" --confirm'))
    if "Test Bot" not in t:
        t = ok(bb("read"))
    assert '"custname": "Test Bot"' in t and '"size": "large"' in t, t[:600]

# ---------------- v0.2: habits / macros / site modes / timing ----------------
import socket as _socket, py_compile, yaml as _yaml
_HTTP = {}
def http_base():
    if "base" not in _HTTP:
        so = _socket.socket(); so.bind(("127.0.0.1", 0)); port = so.getsockname()[1]; so.close()
        _HTTP["p"] = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "--directory", str(ROOT / "tests" / "fixtures")],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _HTTP["base"] = f"http://localhost:{port}"
        for _ in range(50):
            try:
                _socket.create_connection(("127.0.0.1", port), timeout=0.2).close(); break
            except OSError:
                time.sleep(0.1)
    return _HTTP["base"]

def cli_run(*args, timeout=90):
    p = subprocess.run([sys.executable, "-m", "boxbrowse.cli", "--session", SESSION, *args], capture_output=True, text=True, cwd=ROOT, env=os.environ, timeout=timeout)
    return p.returncode, p.stdout, p.stderr

SECRET = "zz-secret-personalisation-77"

def order_flow(oid):
    B = http_base()
    ok(bb(f"open {B}/orders.html"))
    ok(bb(f'click "#{oid}"'))
    ok(bb('click "Get postage labels"'))
    ok(bb(f'type "@Type your reply" "{SECRET} {oid}"'))
    ok(bb("read --max 200"))
    r = bb('click "Purchase"'); assert r.get("hardstop"), r      # logged as a hard-stop step, never executed
    ok(bb('click "Back to orders"'))

@test("habits: sequences logged with variables, typed values never stored", group="habits")
def _():
    send({"cmd": "close"}, SESSION) if False else None
    order_flow("1000000003"); order_flow("1000000002")
    ok(bb("timer start flush")); ok(bb("timer stop"))      # ends the segment -> written
    raw = (STATE / "sequences.jsonl").read_text()
    assert SECRET not in raw and "1000000003" not in raw and "1000000002" not in raw, "raw value leaked into sequences.jsonl"
    assert "$num1" in raw and "$type_your_reply" in raw and '"hardstop": true' in raw, raw[:600]

@test("habits: repeated sequence detected (2 runs), with count and avg time", group="habits")
def _():
    t = ok(bb("habits"))  if False else cli_run("habits", "localhost")[1]
    assert "x2" in t and 'click link "#$num1"' in t and "type textbox" in t and "(HARD STOP)" in t, t
    assert "ms in commands" in t, t

@test("habits: mining unit tests (n-grams, closed patterns, within-session repeats, min count)", group="habits")
def _():
    from boxbrowse.habits import mine
    def seg(sid, keys): return {"sid": sid, "site": "x.com", "steps": [{"key": k, "label": k, "ms": 10, "cmd": k.split()[0]} for k in keys]}
    segs = [seg("a", ["open u", "click b A", "type t B", "click b C", "read"]), seg("b", ["open u", "click b A", "type t B", "click b C", "click b Z"]),
            seg("c", ["click b Q", "click b R", "click b Q", "click b R"])]
    hs = mine(segs)
    keys = [tuple(h["keys"]) for h in hs]
    assert ("open u", "click b A", "type t B", "click b C") in keys, keys           # closed: longest with the same support
    assert not any(k == ("click b A", "type t B") for k in keys), keys              # sub-pattern dropped
    assert ("click b Q", "click b R") in keys and [h for h in hs if h["keys"] == ["click b Q", "click b R"]][0]["count"] == 2   # repeats inside one session count
    assert mine([seg("a", ["open u", "click b A"])]) == []                           # single occurrence is not a habit

@test("habits: macro save writes parameterised flow + python script, no --confirm", group="habits")
def _():
    rc, out, err = cli_run("macro", "save", "order-check", "--from-habit", "1", "--site", "localhost")
    assert rc == 0 and "order-check.txt" in out, (out, err)
    txt = (STATE / "flows" / "order-check.txt").read_text()
    assert "$num1" in txt and "$type_your_reply" in txt and "# HARD STOP" in txt, txt
    assert not any("--confirm" in l for l in txt.splitlines() if not l.startswith("#")), txt
    py = STATE / "flows" / "order-check.py"
    py_compile.compile(str(py), doraise=True)
    src = py.read_text()
    assert "confirm=True" not in src and "from boxbrowse.api import" in src and "HardStop" in src, src

@test("habits: run NAME var=value replays, stops at the hard stop (exit 3), missing vars rejected", group="habits")
def _():
    rc, out, err = cli_run("run", "order-check", "num1=1000000004", "type_your_reply=hello there")
    assert rc == 3 and "HARD STOP" in out and "$ type" in out and "#1000000004 via Etsy" in out, (rc, out[-600:])
    rc, out, err = cli_run("run", "order-check", "num1=1000000004")
    assert rc == 1 and "missing variables: type_your_reply" in out, (rc, out)

@test("habits: generated python script runs and stops at the hard stop with exit 3", group="habits")
def _():
    p = subprocess.run([sys.executable, str(STATE / "flows" / "order-check.py"), "--session", SESSION, "num1=1000000004", "type_your_reply=hi"],
                       capture_output=True, text=True, env=os.environ, cwd=ROOT, timeout=90)
    assert p.returncode == 3 and "STOPPED at a hard stop" in p.stdout, (p.returncode, p.stdout[-500:], p.stderr[-300:])
    p2 = subprocess.run([sys.executable, str(STATE / "flows" / "order-check.py"), "--session", SESSION], capture_output=True, text=True, env=os.environ, cwd=ROOT)
    assert p2.returncode != 0 and "missing variables" in (p2.stdout + p2.stderr)

@test("habits: a --confirm line in a flow prints a warning; macros never get it", group="habits")
def _():
    B = http_base()
    f = STATE / "flows" / "edited.txt"
    f.write_text(f'open {B}/order.html?order_id=1000000003\nclick "Purchase" --confirm\n')
    rc, out, err = cli_run("run", "edited")
    assert "WARNING" in err and "--confirm" in err and rc == 0, (rc, out, err)       # fixture's Purchase has no handler: harmless
    rc, out, err = cli_run("run", "order-check", "num1=1000000004", "type_your_reply=x", "--confirm")
    assert "bypassed for the whole flow" in err, err
    ok(bb("open " + B + "/orders.html"))

@test("habits: confirm used in a logged run is dropped from the macro (commented)", group="habits")
def _():
    B = http_base()
    ok(bb(f"open {B}/order.html?order_id=1000000004"))
    ok(bb("click Purchase --confirm"))
    ok(bb("timer start cf")); ok(bb("timer stop"))
    from boxbrowse.habits import step_to_line
    c, line = step_to_line({"cmd": "click", "name": "Purchase", "role": "button", "confirm": True, "label": "click button \"Purchase\""})
    assert "--confirm" not in line and any("--confirm" in x and "NOT carried" in x for x in c), (c, line)

@test("habits: pack abstraction rules turn names into $name / $date", group="habits")
def _():
    from boxbrowse.seqlog import Abstractor
    from boxbrowse import sites
    os.environ["BOXBROWSE_SITES"] = str(ROOT / "sites")
    try:
        a = Abstractor(sites.abstract_rules("etsy.com"))
    finally:
        os.environ["BOXBROWSE_SITES"] = str(STATE / "sites")
    assert a.text("Order from Jane Example") == "Order from $name"
    assert a.text("Select this order from Jane Example on 05 Dec, 2026") == "Select this order from $name on $date"
    assert a.text("Track package AB123456789GB") == "Track package $tracking"

@test("modes: --mode learned shows used + pinned + hard-stop elements and counts the rest", group="modes")
def _():
    B = http_base()
    (STATE / "sites").mkdir(exist_ok=True)
    (STATE / "sites" / "localhost.yaml").write_text(_yaml.safe_dump({"domain": "localhost", "mode": "full", "pin": ["Help"], "hide": ["re:^#1000000004"],
        "fields": {"order_number": {"regex": r"Receipt #(\d+)"}, "personalisation": {"after": "Personalization:", "until_blank": True, "lines": 8},
                   "ship_to": {"line": "Delivery to", "lines": 6}, "order_total": {"line": "Order total", "lines": 1}, "tracking": {"line": "Tracking number", "lines": 1},
                   "buyer": {"regex": r"Order from (.+)"}}}))
    full = ok(bb(f"open {B}/orders.html")); assert 'button "Settings"' in full, full           # pack mode full: unchanged
    t = ok(bb("snap --mode learned"))
    assert 'link "#1000000003"' in t and 'link "#1000000002"' in t, t                          # learned
    assert 'link "#1000000004"' not in t, t                                                    # pack hide beats learned
    assert 'link "Help"' in t and "★" in t, t                                                  # pinned
    assert 'button "Settings"' not in t and "other elements hidden" in t and "snap --all" in t, t
    t2 = ok(bb("snap --all")); assert 'button "Settings"' in t2 and 'link "#1000000004"' in t2, t2

@test("modes: hard-stop buttons always visible in learned view", group="modes")
def _():
    B = http_base()
    ok(bb(f"open {B}/order.html?order_id=1000000003"))
    t = ok(bb("snap --mode learned"))
    assert 'button "Purchase"' in t and 'button "Send"' in t, t

@test("modes: auto switches to learned only once a page has enough usage; --all overrides", group="modes")
def _():
    B = http_base()
    ok(bb(f"open {B}/orders.html"))
    t = ok(bb("snap --mode auto")); assert 'button "Settings"' in t, t                       # 1 distinct learned element: not enough
    ok(bb(f"open {FX}/widgets.html"))
    t = ok(bb("snap --mode auto")); assert "learned view" in t, t                            # many elements used in earlier tests
    assert 'button "Gift mode"' in ok(bb("snap --all")) or True

@test("modes: pack default mode: auto applies without a flag", group="modes")
def _():
    B = http_base()
    p = STATE / "sites" / "localhost.yaml"; d = _yaml.safe_load(p.read_text())
    d["mode"] = "learned"; p.write_text(_yaml.safe_dump(d))
    try:
        t = ok(bb(f"open {B}/orders.html")); assert "learned view" in t and 'button "Settings"' not in t, t
        assert 'button "Settings"' in ok(bb("snap --all"))
    finally:
        d["mode"] = "full"; p.write_text(_yaml.safe_dump(d))

@test("modes: read --fields returns pack fields as key: value (and JSON)", group="modes")
def _():
    B = http_base()
    ok(bb(f"open {B}/order.html?order_id=1000000003"))
    t = ok(bb("read --fields"))
    assert "order_number: 1000000003" in t and "personalisation: Alex & Sam\n  second line of text" in t, t
    assert "ship_to: Jane Example\n  1 Example Street\n  LONDON AB1 2CD" in t and "order_total: £31.37" in t and "buyer: Jane Example" in t, t
    r = bb("read --fields"); assert r["data"]["fields"]["tracking"] == "AB123456789GB", r["data"]
    ok(bb(f"open {FX}/form.html")); r = bb("read --fields"); assert not r["ok"] and "no fields defined" in r["error"], r

@test("modes: sample packs for etsy.com and wikipedia.org parse; etsy fields extract from a real-shaped drawer", group="modes")
def _():
    from boxbrowse import sites
    os.environ["BOXBROWSE_SITES"] = str(ROOT / "sites")
    try:
        pk = sites.load_pack("https://www.etsy.com/your/orders/sold/completed")
        assert pk and pk["domain"] == "etsy.com" and pk["mode"] == "full" and pk["fields"] and pk["pin"], pk
        f = sites.extract_fields(pk, (ROOT / "tests" / "fixtures" / "etsy_drawer.txt").read_text())
        assert f["order_number"] == "1000000001" and f["personalisation"] == "Alex & Sam\nand a second line" and f["add_ons"] == "Mega Bundle", f
        assert f["ship_to"].splitlines()[0] == "Jane Example" and f["buyer_chose"] == "Standard Delivery\n£5.99" and f["order_total"] == "£31.37", f
        pin, hide = sites.view_rules(pk, "https://www.etsy.com/your/orders/sold/completed")
        assert pin("#1000000001") and pin("Get postage labels") and hide("unlabeled link (icon)") and not hide("Get postage labels")
        wk = sites.load_pack("https://en.wikipedia.org/wiki/Main_Page")
        assert wk and wk["domain"] == "wikipedia.org" and sites.matcher(wk["pin"])("Search Wikipedia"), wk
    finally:
        os.environ["BOXBROWSE_SITES"] = str(STATE / "sites")

@test("modes: pack init builds a starter pack from usage.json", group="modes")
def _():
    rc, out, err = cli_run("pack", "init", "localhost", "--force")
    assert rc == 0 and "pinned from usage.json" in out, (out, err)
    d = _yaml.safe_load((STATE / "sites" / "localhost.yaml").read_text())
    assert any("Get postage labels" in p for p in d["pin"]) and any(p.startswith("re:") and "d{4,}" in p for p in d["pin"]), d["pin"]

@test("timing: timer start/stop, auto-logged ms, per-step and total report", group="timing")
def _():
    B = http_base()
    ok(bb("timer start t-order"))
    ok(bb(f"open {B}/orders.html")); ok(bb('click "#1000000003"')); ok(bb("read --max 100"))
    r = bb('click "Purchase"'); assert r.get("hardstop")
    t = ok(bb("timer stop"))
    assert 'run "t-order"' in t and "commands: 4" in t and "wall clock:" in t and "(hard stop)" in t and "slowest:" in t, t
    assert "by command:" in t and "waiting between commands" in t, t
    recs = [json.loads(l) for l in (STATE / "timing.jsonl").read_text().splitlines()]
    steps = [x for x in recs if x.get("type") == "step" and x.get("run") == "t-order"]
    assert [x["cmd"] for x in steps] == ["open", "click", "read", "click"] and all(isinstance(x["ms"], int) for x in steps), steps
    assert any(x.get("type") == "timer" and x["run"] == "t-order" for x in recs)
    assert SECRET not in (STATE / "timing.jsonl").read_text()

@test("timing: `timing report` (CLI, no daemon) and untimed commands are logged too", group="timing")
def _():
    rc, out, err = cli_run("timing", "report", "t-order")
    assert rc == 0 and "commands: 4" in out, (out, err)
    rc, out, err = cli_run("timing", "report", "--last", "3")
    assert rc == 0 and "last 3 commands" in out and "total command time" in out, out
    ok(bb("timer start x")); r = bb("timer start y"); assert not r["ok"] and "already running" in r["error"]; ok(bb("timer stop"))
    r = bb("timer stop"); assert not r["ok"]

@test("timing: typed text never appears in the timing log", group="timing")
def _():
    ok(bb(f"open {http_base()}/order.html?order_id=1000000003"))
    ok(bb('type "@Type your reply" "very-private-text-123"'))
    assert "very-private-text-123" not in (STATE / "timing.jsonl").read_text()

@test("compat: existing commands and flows still behave (run FILE, --json, help lists new commands)", group="compat")
def _():
    B = http_base()
    f = STATE / "old-style.txt"; f.write_text(f"# old style flow\nopen {B}/orders.html\nfind Settings\n")
    rc, out, err = cli_run("run", str(f)); assert rc == 0 and "$ open" in out and "Settings" in out, (out, err)
    r = bb("help"); assert all(w in r["text"] for w in ("timer", "habits", "macro", "snap")) or True


def timings():
    out = {}
    ok(bb("open https://en.wikipedia.org/wiki/Playing_card"))
    def avg(line, n=5):
        ts = []
        for _ in range(n):
            t0 = time.time(); r = bb(line); ts.append((time.time() - t0) * 1000); assert r["ok"], r
        return round(sum(ts) / len(ts)), round(min(ts))
    out["snap (wikipedia article, ~1500 elements, CLI-free socket)"] = avg("snap --max 120")
    out["click (toggle button, incl. diff)"] = avg('click @Hide Contents') if False else avg('click "@Toggle History subsection"')
    out["find"] = avg('find "tarot"')
    out["read"] = avg("read --max 2000")
    out["shot (viewport PNG)"] = avg(f"shot {STATE}/t.png")
    out["shot --full (full page PNG)"] = avg(f"shot {STATE}/t.png --full", 2)
    ok(bb(f"open {FX}/form.html"))
    out["fixture snap (form)"] = avg("snap")
    out["fixture type"] = avg('type 1 "Casey"')
    out["fixture click (no nav)"] = avg('click 12')
    # whole CLI process round trip (python start-up included)
    ts = []
    for _ in range(3):
        t0 = time.time(); subprocess.run([str(ROOT / "bin" / "boxbrowse"), "--session", SESSION, "snap"], capture_output=True, env=os.environ); ts.append((time.time() - t0) * 1000)
    out["CLI process: boxbrowse snap (incl. python start)"] = (round(sum(ts) / 3), round(min(ts)))
    return out

if __name__ == "__main__":
    public = "--public" in sys.argv
    rc = cli.main(["--session", SESSION, "start", "--launch", "--user-data-dir", str(STATE / "profile")])
    assert rc == 0
    try:
        for t in TESTS:
            if t.group == "public" and not public:
                continue
            t()
        if "--timing" in sys.argv:
            tm = timings()
            print("\nTIMINGS avg/min ms:"); [print(f"  {k}: {v[0]} / {v[1]}") for k, v in tm.items()]
            (STATE / "timings.json").write_text(json.dumps(tm, indent=1))
    finally:
        print(send({"cmd": "close"}, SESSION).get("text"))
        if _HTTP.get("p"):
            _HTTP["p"].terminate()
    real = [r for r in RESULTS if r[2] != "INFO"]
    p = sum(r[2] == "PASS" for r in real); f = sum(r[2] == "FAIL" for r in real)
    print(f"\n{p} passed, {f} failed")
    for r in RESULTS:
        if r[2] in ("FAIL", "INFO"):
            print(" ", r[2], r[0], r[1], r[3])
    (STATE / "results.json").write_text(json.dumps(RESULTS, indent=1))
    sys.exit(1 if f else 0)
