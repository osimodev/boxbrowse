# Examples

`demo.html` is a public, login-free sample page used in the recorded boxbrowse demo (open, read, find, click, macro, hard stop).

Serve it locally and point boxbrowse at it:

```bash
python3 -m http.server 8760 --bind 127.0.0.1 --directory examples
boxbrowse start --launch --user-data-dir ./profile --chrome /usr/bin/google-chrome
boxbrowse open http://127.0.0.1:8760/demo.html
```

The Buy now and Send buttons are hard-stop targets (exit code 3 unless you pass `--confirm`).
