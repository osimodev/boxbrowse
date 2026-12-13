# Changelog

## 2026-12-13

Plain-English summary of what changed since the last published version.

- **Duplicate-send guard (new).** If two runs share one browser and both reach the same Send button, boxbrowse now stops the second one. A run takes a claim on a job first, every send is written to a ledger (so the same text or file can't go out twice), the conversation can be re-read just before Send, and the whole check happens under one lock. See "Duplicate-send guard" in the README, `bin/job_claim.py` and `tests/test_sendguard.py`. Blocked sends exit with code 5.
- **Exact-match stop words.** A hard-stop word written `=Apply` only matches a label that is exactly "Apply", so "Apply changes" stays allowed.
- **Flows.** `# default NAME=VALUE`, optional `# if $NAME` ... `# endif` blocks, `run NAME --until TEXT` (dry run that stops before a step), and `wait ms N`. A text-only run can pass an empty `image=`.
- **Fixes.** A named element that the page re-rendered is found again instead of timing out. `read` falls back to the whole page when `<main>` is nearly empty. Custom-select options inside an open modal are listed with the modal. `find` always takes a fresh look at the page. The Python API accepts default variables.
