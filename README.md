# boxbrowse: a text-mode browser for AI agents

> An independent open-source project, built with Grok. Not an official xAI or Grok product.
> Website: <https://osimodev.github.io/boxbrowse/> · Hub: <https://osimodev.github.io/> · There is no PyPI package yet, so install from GitHub (below).

boxbrowse is a text-mode browser for AI agents: a CLI headless-browser tool that lets a bot use a real Chrome **without looking at it**. The page comes back as a short numbered list,
and the bot answers with commands:

```
$ boxbrowse open https://httpbin.org/forms/post
URL: https://httpbin.org/forms/post
[1] textbox "Customer name:"
[6] radio "Large" (unchecked)
[7] checkbox "Bacon" (unchecked)
[13] button "Submit order"
$ boxbrowse type 1 "Test Bot"
typed "Test Bot" into [1] "Customer name:"
~ [1] textbox "Customer name:" (= "Test Bot")
$ boxbrowse click 13
ERROR: HARD STOP: target matches "Submit order" ... Re-run with --confirm only if the owner approved this exact step.
```

A background daemon keeps the browser open, so each command returns in milliseconds (see Speed below).
The CLI, a localhost HTTP/JSON API and an MCP (stdio) server all share one action schema.

[![boxbrowse demo](docs/assets/demo.gif)](https://osimodev.github.io/boxbrowse/assets/demo.mp4)

A 37-second real run against the public sample page in [`examples/demo.html`](examples/demo.html): open, a timed `read` (5 ms of command time), find, click, a learned macro, then a hard stop on **Buy now** (exit code 3). [Watch the 1080p video](https://osimodev.github.io/boxbrowse/assets/demo.mp4).


## Install

```bash
pipx install git+https://github.com/osimodev/boxbrowse   # or: pip install git+https://github.com/osimodev/boxbrowse   (from a checkout: pip install -e .)
playwright install chromium                    # only if you don't point it at an existing Chrome
```

Configuration comes only from env vars or flags:

| env | meaning | default |
|---|---|---|
| `BOXBROWSE_HOME` | state dir (sockets, usage.json, hardstop.txt, downloads) | `~/.boxbrowse` |
| `BOXBROWSE_CHROME` | Chrome/Chromium binary | Playwright's Chromium |
| `BOXBROWSE_PROTECTED_DIRS` | colon list of profile dirs `start --launch` must refuse | none |
| `BOXBROWSE_SESSION` | session name (or `--session NAME`) | `default` |
| `BOXBROWSE_HARDSTOP` / `BOXBROWSE_HARDSTOP_FILE` | hard-stop words (comma list / file) | built-in list |
| `BOXBROWSE_SETTLE_MS` | wait after each action before diffing | 150 |
| `BOXBROWSE_MAX_LINES` | snap line cap | 120 |
| `BOXBROWSE_TOKEN` | fixed HTTP token (else random, saved in `run/<session>.token`, mode 600) | random |

`bin/boxbrowse` is an optional wrapper for running from a git checkout without installing.

## Sessions

```bash
boxbrowse start --launch --user-data-dir ~/bb-profile          # own headless browser (add --headed for a window)
boxbrowse --session mine start --cdp http://127.0.0.1:9222     # attach to a Chrome started with --remote-debugging-port
boxbrowse --session mine snap
boxbrowse stop                                                  # launch: closes the browser; cdp: only detaches
```

Optional: `--http-port 0` (random port, written to `run/<session>.port`) opens `POST /v1/action` on 127.0.0.1 with
`Authorization: Bearer <token>`; `--proxy http://host:port`; `--chrome PATH`.

## Commands

| command | what it does |
|---|---|
| `open URL` | navigate and snap |
| `snap [--all] [--images] [--max N]` | numbered elements, headings, alerts, dialogs, tooltips; frequently used first (★) |
| `click N` / `click "visible text"` / `click "@label"` | click; `@label` uses the learned element for this page (no fresh snap needed) |
| `type N "text" [--enter] [--append]` | fill text, date, time, range, color, contenteditable |
| `select N "option"` | native `<select>` or custom combobox/listbox |
| `check N [--off]` | checkbox, radio, switch |
| `hover N`, `drag N M`, `press KEY`, `scroll [down|up|top|bottom|N]` | |
| `wait text|gone|sel|nav|idle|ms X [--timeout MS]` | wait for text, text gone, CSS selector, URL change, network idle, or a fixed pause (`wait ms 800`, max 10 s) |
| `read [--max N]`, `find "text"` | main text; matching elements + text snippets (all frames) |
| `tabs`, `tab N`, `newtab [URL]`, `back`, `forward`, `reload`, `frames` | |
| `dialog accept ["prompt text"] [--confirm]` / `dialog dismiss` | arm the next alert/confirm/prompt (default: alerts OK, confirm/prompt dismissed) |
| `upload N file...`, `downloads` | file inputs, including hidden ones behind a styled button; downloads saved to `$BOXBROWSE_HOME/downloads` |
| `describe-image N`, `ocr [N]`, `peek [N] [--base64]`, `shot [path] [--full]` | eyes, as a last resort (see below) |
| `top` | most-used actions learned for this page pattern |
| `events`, `status`, `eval JS`, `run FILE [--keep-going]`, `close` | |

Global flags: `--json` (full result object), `--session NAME`, `--confirm`, `--timeout MS`.
Labels with spaces must be quoted as one argument: `click "@Get shipping labels"`.

**Open panels:** while a modal dialog is open, `snap` lists only the modal's elements and says how many background ones are hidden; `read` automatically reads the open dialog or side drawer (`read --page` for the whole page).
Attach mode (`--cdp`) opens its own tab, refuses `tab N` on anyone else's tabs, hides their titles/URLs in `tabs`, and `stop` closes only its own tabs.
A plain-text click that matches several elements prints a WARNING; use a number from `find` to be exact.

**Numbering:** numbers stay valid until the next `snap`. After each action you get a diff:
`~` changed element, `+ [57]` new element (with a fresh number, so old numbers still work), `- gone`, `!` alert/toast,
`▣` dialog, `💬` tooltip, `»` page event (navigation, popup, download, JS dialog, page error).
If the page navigated, you get a fresh numbered summary instead.

**Batch:** `boxbrowse run flow.txt` runs one command per line (`#` comments) and stops at the first failure or hard stop. `run NAME --until TEXT` is a dry run that stops before the first step containing TEXT.
Flows can declare defaults (`# default note=hello`) and optional blocks (`# if $image` ... `# endif`, skipped when the variable is missing or empty).

## Safety

* **Hard stops.** click, type, select, check, press Enter (when it would submit a form) and accepting a confirm() are refused when the
  element's label matches a hard-stop word: pay, purchase, buy, checkout, place order, refund, delete, cancel order, log out,
  sign out, send, publish, and so on. Edit `$BOXBROWSE_HOME/hardstop.txt` to change them. Pass `--confirm` only when the owner approved that exact step.
  Exit code 3 means a hard stop.
* **Exact-match stop words.** A word written `=Apply` in `hardstop.txt` (or `BOXBROWSE_HARDSTOP`) matches only a label that is exactly that word, so "Apply" is stopped but "Apply changes" is not.
* **Duplicate-send guard.** When several runs share one browser, a confirmed `click Send --confirm` with a draft in a compose box is checked first (see below). Exit code 5 means the send was blocked as a duplicate. Don't retry it.
* `eval` is not guarded. Treat it as a power tool.
* `start --launch` refuses `BOXBROWSE_PROTECTED_DIRS` and any profile that's already in use (SingletonLock). To use a live window, attach with `--cdp`.
  `close` in cdp mode only detaches and never closes that browser.
* Sockets and tokens are user-only (mode 600). HTTP binds to 127.0.0.1 unless you pass `--http-host`.

## Duplicate-send guard

Two runs working the same job through one browser can both press Send. `boxbrowse/sendguard.py` stops that with four layers:

1. **Claim.** `python3 bin/job_claim.py take JOB --run RUN` (exit 0 you have it, exit 10 another live run holds it, so skip the job). Claims are created atomically, expire after 30 minutes and are renewed by every guarded send.
2. **Ledger.** Every guarded send is written to `<jobs dir>/<JOB>/sent_messages.jsonl`. The same text (ignoring case, emoji and spacing), the same file bytes (SHA-256) or the same `--step` label is refused.
3. **Thread check.** Optionally, the conversation is read again right before the click and the send is refused if the same text is already there.
4. **One lock.** The check, the click and the ledger write all happen under one file lock.

```
python3 bin/job_claim.py take T-1042 --run run-a          # skip the job if this exits 10
boxbrowse click "Send" --confirm --job T-1042 --run run-a --step first-reply
python3 bin/job_claim.py ledger T-1042                    # what has gone out
python3 bin/job_claim.py void T-1042 --index 0 --reason "did not really send"
```

`--allow-repeat` overrides the duplicate checks for one send (and is logged as such). With no `--job`, the page URL (without its query string) is used as the job id. Environment: `SENDGUARD_JOB`, `SENDGUARD_RUN`, `SENDGUARD_STEP`, `SENDGUARD_JOBS_DIR`, `SENDGUARD_REQUIRE_CLAIM=1`, `SENDGUARD_DISABLE=1`.

Settings live in `$BOXBROWSE_HOME/sendguard.json` (all optional): `jobs_dir`, `claim_ttl`, `recent_text_hours`, `job_url_regex` (first group is the job id), and the page adapter `compose_selector`, `send_label_regex`, `message_selector`, `mine_selector`, `attachment_selector`, `time_selector`. The thread check is on only when `message_selector` is set, for example:

```json
{"message_selector": ".msg", "mine_selector": ".msg.outgoing", "time_selector": "time[datetime]", "job_url_regex": "/tickets/(\\d+)"}
```

Files added with `upload` are hashed so the same file can't go out twice under another name. An internal error in the guard never blocks work; only a deliberate block stops a send. Tests: `python3 tests/test_sendguard.py`.

## Learning

Every successful click, type, select, check, upload or drag bumps `usage.json`, keyed by
`domain/normalised/path` (numbers become `:n`, long slugs `:slug`) and an element signature (role, label, stable id/name/test-id/href).
The score is count × 0.5^(age/14 days). Elements scoring 2 or more are starred and listed first in `snap`, and `click "@label"` prefers them.
Every `peek` is logged under `__peeks__`, so you can see which sites still need eyes.

## Learning your repeated work (v0.2)

boxbrowse watches what a bot does and turns repeats into reusable flows. Typed values are never stored (only `<N chars>`);
digit runs of 4+ become `$num1…`, dates become `$date`, typed fields become `$field_name` variables.

```
boxbrowse habits [site]                          # repeated sequences (2+ times), with count and average time
boxbrowse macro save NAME --from-habit N [--site DOMAIN]   # writes flows/NAME.txt and flows/NAME.py
boxbrowse macro list
boxbrowse run NAME var=value [var=value …]       # replay a saved flow (hard stops still apply)
python flows/NAME.py [--session S] var=value …   # the same flow as a Python script (uses boxbrowse.api.Browser)
```

* Hard-stop steps are written as comments and a macro never includes `--confirm`. If you edit `--confirm` into a flow, `run` prints a warning.
  `run --confirm` bypasses hard stops for the whole flow and says so loudly. Only use it on an owner-approved flow.
* A python script exits 3 at a hard stop, 1 on any other failure, and prints which step it stopped at.
* Logs live in `state/sequences.jsonl`; flows in `flows/` (`BOXBROWSE_FLOWS`).

## Site modes and site packs (v0.2)

A site can have a dedicated, cut-down view that shows only what you use.

```
boxbrowse snap --mode learned     # only elements you used before, pinned ones, key headings/text, and every hard-stop button
boxbrowse snap --mode auto        # learned once a page has enough usage, otherwise full
boxbrowse snap --all              # everything, whatever the mode
boxbrowse read --fields           # key: value lines named by the site pack (order_number: …, buyer: …)
boxbrowse pack init DOMAIN [--mode auto] [--force]   # starter pack from usage.json
boxbrowse pack show DOMAIN | boxbrowse pack list
```

A learned view ends with one line, `N other elements hidden (snap --all to see them)`. Hard-stop buttons are never hidden.
A pack is `sites/<domain>.yaml` (`BOXBROWSE_SITES`): `mode: full|learned|auto`, `pin:` and `hide:` (substring or `re:` patterns),
`pages:` per-path overrides, `fields:` (regex / line / after specs), `abstract:` regex rules for variables.
Packs default to `mode: full`, so nothing changes until you opt in. Sample packs ship in `sites/` for `etsy.com` (seller order screens, generic labels only) and `wikipedia.org`; copy them into your `BOXBROWSE_SITES` directory.
Auto mode needs `BOXBROWSE_AUTO_MIN_USES` (6) uses of the page and `BOXBROWSE_AUTO_MIN_ELEMENTS` (3) distinct elements; `BOXBROWSE_MODE` sets a default.

## Timing (v0.2)

```
boxbrowse timer start LABEL     # e.g. the order number
… do the work …
boxbrowse timer stop
boxbrowse timing report [LABEL] [--last N]   # per-step ms, gaps, command total, wall clock, idle/bot time, slowest steps
```

Every command's time is logged to `state/timing.jsonl` automatically.

## What still needs eyes

`snap` marks these lines `[N] needs-peek: <reason>`:
* `<canvas>`/WebGL-drawn UIs. Use `ocr N` (tesseract) or `peek N`.
* Captcha/bot-check iframes (DataDome, reCAPTCHA, hCaptcha, Turnstile). A human has to solve them.
* Image-only buttons/links with no text, alt, title or aria label. `peek N` gives a cropped PNG.
* PDFs in the built-in viewer. Download the file, or use `peek`/`ocr`.
* Image content itself (photos, a buyer's uploaded picture). Use `snap --images`, then `describe-image N` (src, alt, size, crop file).
* Closed shadow roots, and pages that draw text into images, can't be read.

## Speed (reference machine: 8 vCPU, 16 GB, no GPU; headless Chrome 157)

| step | avg ms |
|---|---|
| `snap` on a Wikipedia article (~1,500 elements, capped at 120 lines, ~5 KB text) | 176 |
| `click` on Wikipedia, including the post-click diff | 533 |
| `type` / `click` on a normal form | 170 / 183 |
| `read` | 8 |
| `find` | 166 |
| CLI round trip, including Python start-up (`boxbrowse snap`) | 49 |
| `shot` viewport PNG (about 490 KB to send to a vision model) | 95 |
| `shot --full` | ~2,000 |

A screenshot loop costs a capture, a ~0.5 MB image for the model to read and a coordinate guess for every step.
A snap is about 100× smaller and gives exact targets.

## Tests

`python tests/run_tests.py [--public] [--timing]`. Local fixtures in `tests/fixtures/` cover forms, iframes (nested and cross-origin),
shadow DOM, dynamic content, duplicate labels, unlabeled icons, every input type, custom dropdowns, switches, hover menus, tooltips, tabs, accordions,
modals, alert/confirm/prompt, toasts, validation errors, file choosers, drag and drop, infinite scroll, canvas/ocr/peek, captcha/PDF flags,
page events, learning, repeat-flow habits and macros, site modes and packs, timing, hard stops, the HTTP API and MCP. Public tests (`--public`): example.com, Wikipedia and httpbin forms.
It uses its own throwaway profile in `tests/state/`.

## MCP

`boxbrowse-mcp` (or `python -m boxbrowse.mcp_server`) speaks MCP over stdio. It has two tools: `browse` (a CLI-style command string) and
`browse_action` (`{cmd, args, opts}`). It forwards to the running session named by `BOXBROWSE_SESSION`. Start the session first.

---

If you installed it and enjoyed it, don't buy us a coffee. All I ask is that you watch at least one of [our YouTube videos](https://www.youtube.com/@jnjaistudio) in full.
