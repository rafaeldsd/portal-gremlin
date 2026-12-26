"""Local server: delivers the window and takes its requests, only inside this computer."""
import json
import re
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

import core as n
import network
from config import AQUI, ARTE, CODIGO, PASTA, PORTA, registar_erro


def ler_chave():
    """A secret kept in the player's own folder: another Windows user of this PC can reach the port, but can't read it."""
    f = PASTA / "key.txt"
    try:
        k = f.read_text(encoding="ascii").strip()
    except (OSError, ValueError):
        k = ""
    if not re.fullmatch(r"[\w-]{32}", k):
        k = secrets.token_urlsafe(24)
        f.write_text(k, encoding="ascii")
    return k


CHAVE = ler_chave()
COOKIE = f"gremlin{PORTA}"


def servidor():
    class H(BaseHTTPRequestHandler):
        timeout = 30  # an unfinished request doesn't keep its thread for ever

        def log_message(self, *a):
            pass

        def enviar(self, cod, corpo=b"", tipo="application/json; charset=utf-8", nonce="nenhum", guardar=False, cookie=""):
            self.send_response(cod)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(corpo)))
            self.send_header("Cache-Control", "max-age=86400" if guardar else "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if cookie:
                self.send_header("Set-Cookie", f"{COOKIE}={cookie}; HttpOnly; SameSite=Strict; Path=/")
            # only the page's own code runs, and the page only talks to this app
            self.send_header("Content-Security-Policy", f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; img-src 'self'; "
                             "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(corpo)

        def local(self):  # stops a site open in the browser from talking to the app
            return self.headers.get("Host") in (f"127.0.0.1:{PORTA}", f"localhost:{PORTA}") and self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin")

        def meu(self):  # the player's own window, or the app opened a second time
            return self.headers.get("X-Key") == CHAVE or f"{COOKIE}={CHAVE}" in (self.headers.get("Cookie") or "").split("; ")

        def do_GET(self):
            if not self.local():
                return self.enviar(403)
            if self.path == "/api/versao":  # tells a second copy that the app is open; nothing personal
                return self.enviar(200, CODIGO.encode())
            u = urlsplit(self.path)
            if not (self.meu() or u.path == "/" and parse_qs(u.query).get("k") == [CHAVE]):
                return self.enviar(403)
            if u.path == "/":
                x = secrets.token_urlsafe(16)
                return self.enviar(200, (AQUI / "window.html").read_bytes().replace(b"<script>", f'<script nonce="{x}">'.encode()), "text/html; charset=utf-8", x, cookie=CHAVE)
            if self.path in ARTE:
                return self.enviar(200, ARTE[self.path].read_bytes(), "image/webp", guardar=True)
            if self.path.startswith("/img/"):  # the name is looked up in a fixed list: it's never a path
                d = network.imagem(unquote(self.path[5:])) if self.server.app.cfg["imagens"] else None
                return self.enviar(200, d, "image/webp", guardar=True) if d else self.enviar(404)
            if self.path == "/api/arvore":
                return self.enviar(200, self.server.app.desenho)
            if self.path == "/api/estado":
                try:
                    return self.enviar(200, json.dumps(self.server.app.ver(), ensure_ascii=False).encode())
                except Exception:
                    registar_erro()
                    return self.enviar(500)
            if self.path == "/api/eventos":
                return self.eventos()
            self.enviar(404)

        def eventos(self):
            app = self.server.app
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            with app.lock:
                app.clientes += 1
            vista = -1
            try:
                while True:
                    with app.nova:  # sleeps until there is news; sending every 3 seconds detects a closed window
                        app.nova.wait_for(lambda: app.versao != vista, 3)
                        vista = app.versao
                    self.wfile.write(f"data: {vista}\n\n".encode())
                    self.wfile.flush()
            except OSError:
                pass
            finally:
                with app.lock:
                    app.clientes -= 1
                    app.sem_clientes_desde = time.time()

        def do_POST(self):
            if not self.local() or not self.meu() or self.headers.get("X-Gremlin") != "1":
                return self.enviar(403)
            app = self.server.app
            if self.path == "/api/sair":
                app.sair = True
                return self.enviar(200, b"{}")
            try:
                maximo = n.MAX_BUILD * 2 if self.path == "/api/importar" else 100_000
                tam = int(self.headers.get("Content-Length") or 0)
                if not 0 <= tam <= maximo:
                    return self.enviar(413)
                d = json.loads(self.rfile.read(tam))
                if self.path == "/api/importar":
                    with app.lock:
                        erro = app.importar_build(str(d["nome"]), str(d["texto"]).encode())
                    return self.enviar(200, json.dumps({"erro": erro}).encode())
                ok = isinstance(d, dict) and app.acao(d)
            except (ValueError, KeyError, TypeError, RecursionError):
                registar_erro()  # a real bug here would otherwise leave no trace
                ok = False
            except Exception:
                registar_erro()
                return self.enviar(500)
            self.enviar(200 if ok else 400, b"{}")

    class S(ThreadingHTTPServer):
        allow_reuse_address = False  # on Windows, True would let two copies open on the same port
        daemon_threads = True

    return S(("127.0.0.1", PORTA), H)
