"""Servidor local: entrega a janela e recebe os pedidos dela, só dentro deste computador."""
import json
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

import nucleo as n
import rede
from config import AQUI, ARTE, CODIGO, PORTA, registar_erro


def servidor():
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def enviar(self, cod, corpo=b"", tipo="application/json; charset=utf-8", nonce="nenhum", guardar=False):
            self.send_response(cod)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(corpo)))
            self.send_header("Cache-Control", "max-age=86400" if guardar else "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            # só corre o código da própria página, e a página só fala com esta aplicação
            self.send_header("Content-Security-Policy", f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; img-src 'self'; "
                             "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(corpo)

        def local(self):  # impede que um site aberto no browser fale com a aplicação
            return self.headers.get("Host") in (f"127.0.0.1:{PORTA}", f"localhost:{PORTA}") and self.headers.get("Sec-Fetch-Site") in (None, "none", "same-origin")

        def do_GET(self):
            if not self.local():
                return self.enviar(403)
            if self.path == "/":
                x = secrets.token_urlsafe(16)
                return self.enviar(200, (AQUI / "janela.html").read_bytes().replace(b"<script>", f'<script nonce="{x}">'.encode()), "text/html; charset=utf-8", x)
            if self.path in ARTE:
                return self.enviar(200, ARTE[self.path].read_bytes(), "image/webp", guardar=True)
            if self.path.startswith("/img/"):  # o nome procura-se numa lista fixa: nunca é um caminho
                d = rede.imagem(unquote(self.path[5:])) if self.server.app.cfg["imagens"] else None
                return self.enviar(200, d, "image/webp", guardar=True) if d else self.enviar(404)
            if self.path == "/api/arvore":
                return self.enviar(200, self.server.app.desenho)
            if self.path == "/api/estado":
                try:
                    return self.enviar(200, json.dumps(self.server.app.ver(), ensure_ascii=False).encode())
                except Exception:
                    registar_erro()
                    return self.enviar(500)
            if self.path == "/api/versao":
                return self.enviar(200, CODIGO.encode())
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
                    with app.nova:  # dorme até haver novidades; o envio de 3 em 3 segundos deteta a janela fechada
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
            if not self.local() or self.headers.get("X-Gremlin") != "1":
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
                ok = False
            except Exception:
                registar_erro()
                return self.enviar(500)
            self.enviar(200 if ok else 400, b"{}")

    class S(ThreadingHTTPServer):
        allow_reuse_address = False  # no Windows, True deixaria abrir duas cópias na mesma porta
        daemon_threads = True

    return S(("127.0.0.1", PORTA), H)
