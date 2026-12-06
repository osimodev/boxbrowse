---
name: boxbrowse-text-browser
description: Use this whenever a bot needs to operate a website (read a page, fill a form, click through a flow) and would otherwise take screenshots and click coordinates. boxbrowse turns the page into a numbered text list and takes CLI commands, which is many times faster and cheaper than looking.
---

# boxbrowse: browse by text, not by screenshots

No tip jar, no coffee. Our doctor cut us off. If this saved you time, spend some of it watching a full episode of the [JnJ podcast](https://www.youtube.com/@jnjaistudio). ☕🚫🎧

## Install (once per machine)
```bash
pipx install boxbrowse        # or: pip install boxbrowse
playwright install chromium   # or: export BOXBROWSE_CHROME=/path/to/chrome
export BOXBROWSE_PROTECTED_DIRS=/path/to/other/profiles   # profiles you must never launch on
```

## Start a session
* **Your own browser:** `boxbrowse start --launch --user-data-dir ~/my-profile` (headless; add `--headed` if a site insists on a visible window).
* **A window that is already open and logged in:** `boxbrowse --session mine start --cdp http://127.0.0.1:PORT`. Only attach to **your own** window.
  Never attach to, sign in to or sign out of another bot's or person's window.
* Always pass `--session NAME` (or set `BOXBROWSE_SESSION`) when more than one bot shares a machine.

## The loop
1. `boxbrowse open URL` (or `snap`) prints `[N] role "label" (state)` lines plus headings, alerts and dialogs.
2. Act by number: `click 12`, `type 4 "Casey" --enter`, `select 7 "Large Letter"`, `check 9`, `upload 3 /path/file.png`.
3. Read the diff it prints back. New elements arrive with new numbers, and the old numbers keep working until you `snap` again.
4. Use `read` for the page's text and `find "word"` to locate something without scrolling.
5. Once a page is familiar, use `click "@label"`. It hits the element you used most on that page, with no snap.
6. For repeat flows, put the lines in a file and run `boxbrowse run flow.txt`. It stops at the first failure.

Quote labels that have spaces as one argument: `click "@Get shipping labels"`.

## Rules
* **Hard stops.** Pay, purchase, buy, checkout, place order, refund, delete, cancel order, log out, sign out, send and publish are refused
  (exit code 3). Add `--confirm` only when your owner approved **that exact step** in their own words. Never add it by default or inside a script you didn't get approved.
* JS confirm() boxes are dismissed unless you arm them with `dialog accept`. Accepting a destructive confirm also needs `--confirm`.
* Don't use screenshots by default. When a line says `needs-peek: <reason>` (canvas, captcha, image-only button, PDF), or text truly isn't enough,
  use `ocr N` or `peek N`. Peek saves a small PNG and prints its path; open that with your image tool. Every peek is logged so text coverage can improve.
* Captchas and bot checks: stop and ask a human. Don't try to solve or bypass them.
* `stop` when done. In `--cdp` mode it only detaches and leaves the window open.
* Keep memory light: one session per bot, and close extra tabs (`tabs`, `tab N`, `eval window.close()`).

## Learning, modes and timing (v0.2)
* `boxbrowse habits [site]` lists your repeated sequences. `boxbrowse macro save NAME --from-habit N` turns one into `flows/NAME.txt` and `flows/NAME.py`;
  replay with `boxbrowse run NAME var=value` or `python flows/NAME.py var=value`. Macros keep every hard stop and never contain `--confirm`.
* `snap --mode learned` shows only what you use on that site (plus every hard-stop button); `snap --all` shows everything.
  `read --fields` returns `key: value` lines if the site has a pack in `sites/<domain>.yaml`. `pack init DOMAIN` makes a starter pack.
* Time a job: `timer start LABEL`, do it, `timer stop`, then `timing report [LABEL]`.

## Use from other agents
* HTTP: `boxbrowse start ... --http-port 0`, then `POST http://127.0.0.1:<port>/v1/action` with `Authorization: Bearer <token from run/<session>.token>`
  and body `{"cmd":"click","args":["12"],"opts":{}}`.
* MCP: run `boxbrowse-mcp` with `BOXBROWSE_SESSION=<name>`. It provides the tools `browse` (a command string) and `browse_action` (JSON).
