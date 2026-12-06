# Contributing to boxbrowse

Thanks for helping. boxbrowse is small on purpose: a text view of a web page, a handful of actions, and strong safety defaults.

## Setup
```bash
git clone https://github.com/osimodev/boxbrowse && cd boxbrowse
python3 -m venv .venv && . .venv/bin/activate
pip install -e .
playwright install chromium
python tests/run_tests.py          # offline tests, local fixtures only
python tests/run_tests.py --public # also hits example.com, Wikipedia, httpbin
```

## Ground rules
* **Safety first.** Hard stops (pay, purchase, delete, send, log out ...) must keep refusing without `--confirm`. A change that weakens that needs a test and a clear reason.
* **No personal data, ever.** No real names, order numbers, emails, cookies, tokens or profile paths in code, fixtures, packs or flows. Use placeholders like `Jane Example`, `1000000001`.
* **Site packs and flows** go in `sites/` and `flows/` as generic examples only. Use only labels you can see on the public page.
* **No telemetry, no network calls** except to the pages you ask it to open.
* Keep dependencies to Playwright and PyYAML.
* Add a fixture in `tests/fixtures/` and a test in `tests/run_tests.py` for every behaviour change. Offline tests must pass in CI.
* Keep the README commands table in step with the CLI.

## Pull requests
Small and focused. Describe what the bot sees before and after. By contributing you agree your work is released under the MIT licence.

## Support line
The closing line of the README (and of every osimodev repo README) stays as is: "If you installed it and enjoyed it, don't buy us a coffee. All I ask is that you watch at least one of our YouTube videos in full."
