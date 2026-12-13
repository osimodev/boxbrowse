"""Unit tests for boxbrowse.sendguard, the =word hard-stop rule and the optional-block flow syntax (no browser needed).
Run: python3 tests/test_sendguard.py"""
import json, multiprocessing as mp, os, subprocess, sys, tempfile, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TMP = tempfile.mkdtemp(prefix="sgtest_")
os.environ["SENDGUARD_JOBS_DIR"] = TMP + "/jobs"
os.environ["BOXBROWSE_HOME"] = TMP + "/state"
for k in ("SENDGUARD_RUN", "BOXBROWSE_RUN", "SENDGUARD_JOB", "SENDGUARD_REQUIRE_CLAIM", "SENDGUARD_DISABLE", "BOXBROWSE_HARDSTOP"):
    os.environ.pop(k, None)
from boxbrowse import sendguard as sg

MSG = "All done, hope Y♥️U like it 😊"
passed = 0
def ok(cond, name):
    global passed
    assert cond, "FAIL: " + name
    passed += 1; print("ok  -", name)

def racer(i, q):
    ok_, st = sg.claim_take("job-1", f"run{i}", ttl=60)
    q.put((i, ok_))

def appender(job, i):
    with sg.ledger_lock(job):
        sg.ledger_append(job, {"iso": "t", "status": "sent", "text": f"m{i}", "n": i})

if __name__ == "__main__":
    # --- normalisation
    ok(sg.norm(MSG) == sg.norm("  all done,   hope  Y♥U like it\n"), "norm ignores emoji, case, whitespace")
    ok(sg.norm("Sending pics 🥰🥰🥰") == sg.norm("Sending pics 🥰"), "norm ignores emoji count")
    ok(sg.norm(MSG) != sg.norm("Sending pics 🥰"), "norm keeps different texts different")
    ok(sg.job_path("page-abc") == Path(TMP) / "jobs/_pages/abc", "page-derived ids live under _pages/")
    try:
        sg.job_path("../x"); ok(False, "path traversal refused")
    except ValueError:
        ok(True, "job ids cannot escape the jobs dir")

    # --- claims: 12 racing runs, exactly one winner
    q = mp.Queue(); ps = [mp.Process(target=racer, args=(i, q)) for i in range(12)]
    [p.start() for p in ps]; [p.join() for p in ps]
    res = [q.get() for _ in ps]
    ok(sum(1 for _, w in res if w) == 1, f"12 racing runs -> exactly one claim winner ({[i for i, w in res if w]})")
    winner = [i for i, w in res if w][0]
    c = json.loads((sg.job_path("job-1") / "CLAIM").read_text())
    ok(c["run"] == f"run{winner}" and c["ttl"] == 60 and "pid" in c and c["taken_at"], "CLAIM file has run, pid, ttl, timestamp")
    other = (winner + 1) % 12
    ok(sg.claim_status("job-1", f"run{winner}")["state"] == "mine", "winner sees mine")
    ok(sg.claim_status("job-1", f"run{other}")["state"] == "other", "others see other")
    ok(sg.claim_take("job-1", f"run{winner}")[1]["action"] == "renewed", "same run renews")
    ok(sg.claim_release("job-1", f"run{other}")[0] is False, "non-owner cannot release")
    ok(sg.claim_release("job-1", f"run{winner}")[0] is True and sg.claim_status("job-1")["state"] == "free", "owner releases")
    ok(sg.claim_take("job-2", "old", ttl=1)[0], "short claim taken")
    time.sleep(1.3)
    ok(sg.claim_status("job-2", "new")["state"] == "expired", "claim expires after its TTL")
    okk, st = sg.claim_take("job-2", "new", ttl=60)
    ok(okk and "took over" in st["action"], "stale claim taken over")
    ok(sg.claim_take("job-2", "old")[0] is False, "the old run can no longer take it")
    ok(sg.claim_take("job-3", "pp", ttl=600, pid=999999, pid_strict=True)[0] and sg.claim_status("job-3", "x")["state"] == "expired", "dead pid with strict-pid => stale")
    ok(sg.claim_take("job-4", "pp", ttl=600, pid=999999)[0] and sg.claim_status("job-4", "x")["state"] == "other", "dead pid without strict-pid is NOT stale (TTL decides)")

    # --- ledger
    j = "job-10"
    with sg.ledger_lock(j):
        sg.ledger_append(j, {"iso": "t", "status": "sent", "text": MSG, "image_sha256": "abc123", "step": "first"})
    ok(sg.ledger_check(j, MSG, "", None)[0] == "dup_text", "ledger refuses identical text")
    ok(sg.ledger_check(j, "  all done, hope y♥u LIKE it ", "", None)[0] == "dup_text", "ledger refuses identical text after normalising")
    ok(sg.ledger_check(j, "different", "abc123", None)[0] == "dup_file", "ledger refuses an identical file hash")
    ok(sg.ledger_check(j, "different", "zzz", "first")[0] == "dup_step", "ledger refuses a repeated step label")
    ok(sg.ledger_check(j, "different", "zzz", "second") is None, "ledger allows a new text/file/step")
    ps = [mp.Process(target=appender, args=(j, i)) for i in range(20)]
    [p.start() for p in ps]; [p.join() for p in ps]
    ok(len(sg.ledger_read(j)) == 21, "20 concurrent appends under the lock all landed as valid JSON lines")

    # --- thread check (rows come from the configured page adapter; times are ISO)
    now = datetime.now(timezone.utc)
    iso = lambda mins: (now - timedelta(minutes=mins)).isoformat()
    now_ms = now.timestamp() * 1000
    rows = [{"mine": False, "text": "Hello, I just placed a request", "att": 1, "iso": iso(5)},
            {"mine": True, "text": MSG, "att": 1, "iso": iso(2)},
            {"mine": True, "text": "Sending pics 🥰🥰🥰", "att": 1, "iso": iso(2)}]
    ok(sg.thread_check(rows, MSG, None, now_ms)[0] == "thread_recent_attachment", "thread check blocks a message we just posted with a file")
    ok(sg.thread_check(rows, "sending PICS 🥰", None, now_ms) is not None, "thread check blocks despite emoji/case differences")
    ok(sg.thread_check(rows, "A brand new message", None, now_ms) is None, "thread check lets a new text through")
    r2 = [dict(rows[1], att=0, iso=iso(60))]
    ok(sg.thread_check(r2, MSG, None, now_ms)[0] == "thread_dup_text", "same text without a recent attachment still blocks inside the window")
    ok(sg.thread_check([dict(rows[1], iso=iso(6 * 24 * 60))], MSG, None, now_ms) is None, "an identical text from 6 days ago is not a block")
    ok(sg.thread_check([dict(rows[1], iso=None)], MSG, None, now_ms)[0] == "thread_dup_text", "an unreadable date is treated as recent (safe side)")
    ok(sg.thread_check([], MSG, None, now_ms) is None, "empty/unreadable thread -> no thread block")

    # --- guard_send with a mock page
    from boxbrowse.sendguard import Ctx, Block
    PAGE = {"url": "https://example.test/tickets/77?tab=reply", "compose": True, "text": MSG, "chips": [], "thumbs": 0,
            "found": True, "label": "Send", "type": "", "rows": [], "nrows": 0, "now": now_ms}
    clicks = []
    def do_click():
        clicks.append(time.time()); PAGE["text"] = ""; return {"ok": True}
    def attempt(text, **kw):
        PAGE["text"] = text; PAGE["rows"] = kw.pop("rows", []); PAGE["nrows"] = len(PAGE["rows"])
        ctx = Ctx(**{"job": None, "run": None, "step": None, "allow_repeat": False, "session": "t", **kw})
        try:
            sg.guard_send(ctx, "12", lambda js: dict(PAGE), do_click, lambda r: r["ok"])
            return "sent"
        except Block as b:
            return b.code
    n0 = len(clicks)
    ok(attempt(MSG, job="77", run="A", step="intro") == "sent" and len(clicks) == n0 + 1, "first send goes through (auto-takes the claim for run A)")
    ok(sg.claim_status("77", "A")["state"] == "mine", "the guarded send auto-took the claim")
    L = sg.ledger_read("77")
    ok(len(L) == 1 and L[0]["status"] == "sent" and L[0]["text"] == MSG and L[0]["step"] == "intro", "ledger line written after the send")
    ok(attempt(MSG, job="77", run="A", step="x") == "dup_text" and len(clicks) == n0 + 1, "same text again by the same run -> blocked, no click")
    ok(attempt("Sending pics 🥰", job="77", run="A", step="intro") == "dup_step" and len(clicks) == n0 + 1, "same step label again -> blocked")
    ok(attempt("Something else", job="77", run="B") == "claim_held" and len(clicks) == n0 + 1, "another run B cannot send while A holds the claim")
    ok(attempt("Something else", job="77") == "claim_held", "a caller with no run id is also blocked while a live claim exists")
    ok(attempt("Sending pics 🥰", job="77", run="A", step="second") == "sent" and len(clicks) == n0 + 2, "A can send its next message")
    ok(attempt(MSG, job="77", run="A", allow_repeat=True) == "sent" and sg.ledger_read("77")[-1]["status"] == "override", "--allow-repeat overrides the duplicate checks and is logged as override")
    ok(attempt("hello there", job="78", run="C", rows=[{"mine": True, "text": "Hello there 😊", "att": 0, "iso": None}]) == "thread_dup_text", "the thread already holds the text -> blocked even with an empty ledger")
    # same file bytes under another name
    f1 = Path(TMP) / "a.png"; f1.write_bytes(b"png-bytes-1"); f2 = Path(TMP) / "b.png"; f2.write_bytes(b"png-bytes-1")
    sg.note_attach("t", "79", f1)
    PAGE["chips"] = ["a.png"]
    ok(attempt("first text", job="79", run="D") == "sent", "file send #1 ok")
    sg.note_attach("t", "79", f2); PAGE["chips"] = ["b.png"]
    ok(attempt("second text", job="79", run="D") == "dup_file", "identical file bytes under another filename -> blocked")
    PAGE["chips"] = []
    # no job id: keyed by the page URL, no claim needed
    ok(attempt("page text") == "sent" and any((Path(TMP) / "jobs/_pages").glob("*/sent_messages.jsonl")), "no job id: the ledger is keyed by the page URL")
    ok(attempt("page text") == "dup_text", "no job id: a duplicate is blocked through the page ledger")
    # job id derived from the URL by config
    (Path(TMP) / "state/sendguard.json").write_text(json.dumps({"job_url_regex": r"/tickets/(\d+)"}))
    PAGE["url"] = "https://example.test/tickets/80"
    ok(attempt("url text", run="E") == "sent" and sg.claim_status("80", "E")["state"] == "mine", "job_url_regex derives the job id from the URL")
    (Path(TMP) / "state/sendguard.json").unlink()
    # strict mode
    os.environ["SENDGUARD_REQUIRE_CLAIM"] = "1"
    PAGE["url"] = "https://example.test/x"
    ok(attempt("strict text", job="81") == "claim_required", "strict mode: no claim and no run -> blocked with instructions")
    del os.environ["SENDGUARD_REQUIRE_CLAIM"]
    # non-send clicks are untouched
    PAGE["label"] = "Save draft"; PAGE["text"] = "draft"
    ok(sg.is_send_target(PAGE) is False, "a 'Save draft' click is not treated as a Send")
    PAGE["label"] = "Send"; PAGE["text"] = ""
    ok(sg.is_send_target(PAGE) is False, "Send with an empty compose box is not guarded")
    PAGE["label"] = "Resend invoice"; PAGE["text"] = "x"
    ok(sg.is_send_target(PAGE) is False, "'Resend invoice' is not a whole-word Send")

    # --- job_claim.py exit codes
    cli = [sys.executable, str(ROOT / "bin/job_claim.py")]
    run = lambda *a: subprocess.run(cli + list(a), capture_output=True, text=True).returncode
    ok(run("take", "cli-1", "--run", "X") == 0, "job_claim take -> exit 0")
    ok(run("take", "cli-1", "--run", "Y") == sg.EXIT_HELD, "job_claim take by another run -> exit 10")
    ok(run("check", "cli-1", "--run", "Y") == sg.EXIT_HELD and run("check", "cli-1", "--run", "X") == 0, "job_claim check: held for others, fine for the owner")
    ok(run("release", "cli-1", "--run", "X") == 0 and run("check", "cli-1", "--run", "Y") == 0, "job_claim release frees it")

    # --- the exact-match hard-stop rule ("=word")
    from boxbrowse import safety
    hs = Path(TMP) / "hardstop.txt"
    hs.write_text("# test list\ndelete\n=apply\n")
    os.environ["BOXBROWSE_HARDSTOP"] = "delete,=apply"
    safety._cache["mtime"] = None
    ok(safety.check("Apply") == "Apply" and safety.check(" apply. ") == "apply", "=apply matches a label that is exactly 'Apply'")
    ok(safety.check("Apply changes") is None and safety.check("Reapply") is None, "=apply leaves 'Apply changes' allowed")
    ok(safety.check("Delete account") == "Delete", "ordinary words still match as whole words")
    del os.environ["BOXBROWSE_HARDSTOP"]

    # --- optional-block flow syntax
    from boxbrowse.habits import load_flow
    fl = Path(TMP) / "demo.txt"
    fl.write_text("# default note=hello\nopen https://example.test\ntype 1 \"$note\"\n# if $image\nupload 2 $image\n# endif\nwait text Done\n")
    acts, _ = load_flow(str(fl), {})
    ok([a["cmd"] for a in acts] == ["open", "type", "wait"], "an empty optional $image skips its # if block")
    acts, _ = load_flow(str(fl), {"image": "/tmp/pic.png"})
    ok([a["cmd"] for a in acts] == ["open", "type", "upload", "wait"] and acts[2]["args"][1] == "/tmp/pic.png", "a given image keeps the block")
    acts, _ = load_flow(str(fl), {"image": "''"})
    ok(len(acts) == 3, "image='' counts as no image")
    print(f"\nALL {passed} CHECKS PASSED")
