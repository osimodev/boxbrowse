"""Session daemon: owns one browser; serves the action schema over a unix socket (always) and,
optionally, a token-protected HTTP/JSON API on 127.0.0.1."""
import argparse, json, os, queue, secrets, signal, socket, socketserver, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from .config import sock_path, run_dir
from .core import Session

JOBS = queue.Queue()

def submit(action, timeout=300):
    ev, box = threading.Event(), {}
    JOBS.put((action, ev, box))
    if not ev.wait(timeout):
        return {"ok": False, "error": "timeout waiting for browser"}
    return box["res"]

class UnixHandler(socketserver.StreamRequestHandler):
    def handle(self):
        for line in self.rfile:
            if not line.strip():
                continue
            try:
                action = json.loads(line)
            except Exception as e:
                res = {"ok": False, "error": f"bad json: {e}"}
            else:
                res = submit(action)
            self.wfile.write((json.dumps(res, default=str) + "\n").encode())
            self.wfile.flush()

class UnixServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

def make_http(token):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass
        def _send(self, code, obj):
            b = json.dumps(obj, default=str).encode()
            self.send_response(code); self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
        def _auth(self):
            if not secrets.compare_digest(self.headers.get("Authorization", ""), f"Bearer {token}"):
                self._send(401, {"ok": False, "error": "missing/invalid bearer token"}); return False
            return True
        def do_GET(self):
            if self.path == "/v1/health":
                return self._send(200, {"ok": True})
            self._send(404, {"ok": False, "error": "POST /v1/action"})
        def do_POST(self):
            if not self._auth():
                return
            if self.path != "/v1/action":
                return self._send(404, {"ok": False, "error": "POST /v1/action"})
            try:
                n = int(self.headers.get("Content-Length", "0"))
                action = json.loads(self.rfile.read(n) or b"{}")
            except Exception as e:
                return self._send(400, {"ok": False, "error": f"bad json: {e}"})
            self._send(200, submit(action))
    return H

def main(argv=None):
    ap = argparse.ArgumentParser(prog="boxbrowse-daemon")
    ap.add_argument("--session", default="default")
    ap.add_argument("--launch", action="store_true")
    ap.add_argument("--user-data-dir")
    ap.add_argument("--cdp")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--chrome")
    ap.add_argument("--proxy")
    ap.add_argument("--http-port", type=int)
    ap.add_argument("--http-host", default="127.0.0.1")
    o = ap.parse_args(argv)
    sp = sock_path(o.session)
    if sp.exists():
        sp.unlink()
    hs = None
    if o.http_port is not None:
        hs = ThreadingHTTPServer((o.http_host, o.http_port), None)  # bind first so a busy port fails before Chrome starts
    sess = Session(launch=o.launch, user_data_dir=o.user_data_dir, cdp=o.cdp, headed=o.headed, chrome=o.chrome, proxy=o.proxy)
    us = UnixServer(str(sp), UnixHandler)
    os.chmod(sp, 0o600)
    threading.Thread(target=us.serve_forever, daemon=True).start()
    if hs:
        token = os.environ.get("BOXBROWSE_TOKEN") or secrets.token_urlsafe(24)
        tp = run_dir() / f"{o.session}.token"
        tp.touch(0o600); os.chmod(tp, 0o600); tp.write_text(token)
        hs.RequestHandlerClass = make_http(token)
        (run_dir() / f"{o.session}.port").write_text(str(hs.server_address[1]))
        print(f"HTTP on http://{o.http_host}:{hs.server_address[1]}/v1/action (token in {tp})", flush=True)
        threading.Thread(target=hs.serve_forever, daemon=True).start()
    (run_dir() / f"{o.session}.pid").write_text(str(os.getpid()))
    stop = {"v": False}
    signal.signal(signal.SIGTERM, lambda *a: stop.__setitem__("v", True))
    print("READY", flush=True)
    try:
        while not stop["v"]:
            try:
                action, ev, box = JOBS.get(timeout=0.5)
            except queue.Empty:
                continue
            if action.get("cmd") == "close":
                box["res"] = sess.execute(action); ev.set(); break
            box["res"] = sess.execute(action); ev.set()
    finally:
        try:
            if stop["v"]:
                sess.shutdown()
        except Exception:
            pass
        for suffix in (".sock", ".pid", ".token", ".port"):
            try:
                (run_dir() / f"{o.session}{suffix}").unlink()
            except FileNotFoundError:
                pass

if __name__ == "__main__":
    main()
