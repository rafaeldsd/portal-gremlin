"""Local server: delivers the window and takes its requests, only inside this computer."""
import json
import re
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import core as n
import network
from config import HERE, ART, CODE_VERSION, DATA_DIR, PORT, log_error


def read_key():
    """A secret kept in the player's own folder: another Windows user of this PC can reach the port, but can't read it."""
    f = DATA_DIR / "key.txt"
    try:
        k = f.read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        k = ""
    if not re.fullmatch(r"[\w-]{32}", k):
        k = secrets.token_urlsafe(24)
        f.write_text(k, encoding="ascii")
    return k


KEY = read_key()
COOKIE = f"gremlin{PORT}"


def make_server():
    class H(BaseHTTPRequestHandler):
        timeout = 30  # an unfinished request doesn't keep its thread for ever

        def log_message(self, *a):
            pass

        def send(self, code_str, body_text=b"", kind="application/json; charset=utf-8", nonce="none", store=False, cookie=""):
            self.send_response(code_str)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body_text)))
            self.send_header("Cache-Control", "max-age=86400" if store else "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if cookie:
                self.send_header("Set-Cookie", f"{COOKIE}={cookie}; HttpOnly; SameSite=Strict; Path=/")
            # only the page's own code runs, and the page only talks to this app
            self.send_header("Content-Security-Policy", f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; img-src 'self'; "
                             "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body_text)

        def local(self):  # stops a site open in the browser from talking to the app
            return self.headers.get("Host") in (f"127.0.0.1:{PORT}", f"localhost:{PORT}") and self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin")

        def mine(self):  # the player's own window, or the app opened a second time
            return self.headers.get("X-Key") == KEY or f"{COOKIE}={KEY}" in (self.headers.get("Cookie") or "").split("; ")

        def do_GET(self):
            if not self.local():
                return self.send(403)
            if self.path == "/api/version":  # tells a second copy that the app is open; nothing personal
                return self.send(200, CODE_VERSION.encode())
            u = urlsplit(self.path)
            if not (self.mine() or u.path == "/" and parse_qs(u.query).get("k") == [KEY]):
                return self.send(403)
            if u.path == "/":
                x = secrets.token_urlsafe(16)
                return self.send(200, (HERE / "window.html").read_bytes().replace(b"<script>", f'<script nonce="{x}">'.encode()), "text/html; charset=utf-8", x, cookie=KEY)
            if self.path in ART:
                return self.send(200, ART[self.path].read_bytes(), "image/webp", store=True)
            if self.path.startswith("/img/"):  # the name is looked up in a fixed list: it's never a path
                d = network.picture(unquote(self.path[5:])) if self.server.app.cfg["pictures"] else None
                return self.send(200, d, "image/webp", store=True) if d else self.send(404)
            if self.path == "/api/tree":
                return self.send(200, self.server.app.drawing)
            if self.path == "/api/state":
                try:
                    return self.send(200, json.dumps(self.server.app.view(), ensure_ascii=False).encode())
                except Exception:
                    log_error()
                    return self.send(500)
            if self.path == "/api/events":
                return self.events()
            self.send(404)

        def events(self):
            app = self.server.app
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            with app.lock:
                app.clients += 1
            view_of = -1
            try:
                while True:
                    with app.new_one:  # sleeps until there is news; sending every 3 seconds detects a closed window
                        app.new_one.wait_for(lambda: app.version != view_of, 3)
                        view_of = app.version
                    self.wfile.write(f"data: {view_of}\n\n".encode())
                    self.wfile.flush()
            except OSError:
                pass
            finally:
                with app.lock:
                    app.clients -= 1
                    app.no_clients_since = time.time()

        def do_POST(self):
            if not self.local() or not self.mine() or self.headers.get("X-Gremlin") != "1":
                return self.send(403)
            app = self.server.app
            if self.path == "/api/quit":
                app.quit_app = True
                return self.send(200, b"{}")
            try:
                maximum = n.MAX_BUILD * 2 if self.path == "/api/import" else 100_000
                size_of = int(self.headers.get("Content-Length") or 0)
                if not 0 <= size_of <= maximum:
                    return self.send(413)
                d = json.loads(self.rfile.read(size_of))
                if self.path == "/api/import":
                    with app.lock:
                        error = app.import_build(str(d["name"]), str(d["text"]).encode())
                    return self.send(200, json.dumps({"error": error}).encode())
                ok = isinstance(d, dict) and app.action(d)
            except (ValueError, KeyError, TypeError, RecursionError):
                log_error()  # a real bug here would otherwise leave no trace
                ok = False
            except Exception:
                log_error()
                return self.send(500)
            self.send(200 if ok else 400, b"{}")

    class S(ThreadingHTTPServer):
        allow_reuse_address = False  # on Windows, True would let two copies open on the same port
        daemon_threads = True

    return S(("127.0.0.1", PORT), H)
