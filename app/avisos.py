"""O que aparece por cima do jogo: avisos curtos e o lembrete da zona.

São janelas só para ver: os cliques passam para o jogo, e nada aqui lê o ecrã.
"""
import queue
import time

from nucleo import tr
from windows import area, u32

FUNDO, TEXTO, FRACO = "#17130f", "#e9e2d4", "#a79f91"
MARCAS = {"ir": ("➜", "#7cc7b2"), "bonus": ("★", "#e6c36a"), "boss": ("⚔", "#e0776a"), "ponto": ("●", "#7fd18b"),
          "risco": ("▲", "#e59a5e"), "fazer": ("•", "#7cc7b2"), "": ("", FRACO)}
BREVE = 20  # segundos do lembrete, para quem não o quer sempre à vista


def nova_janela(tk, raiz, alfa):
    j = tk.Toplevel(raiz, bg=FUNDO)
    j.withdraw()
    j.overrideredirect(True)
    j.attributes("-topmost", True, "-alpha", alfa)
    j.update_idletasks()
    h = u32.GetParent(j.winfo_id()) or j.winfo_id()
    # transparente a cliques, sem roubar o foco ao jogo, fora da barra de tarefas
    u32.SetWindowLongW(h, -20, u32.GetWindowLongW(h, -20) | 0x20 | 0x80 | 0x80000 | 0x08000000)
    return j


def pintar(tk, j, titulo, linhas, cor, escala, largura, pe=""):
    """Desenha um cartão: título, linhas [marca, texto] e uma nota pequena ao lado do título."""
    for x in j.winfo_children():
        x.destroy()
    px = lambda v: max(1, round(v * escala))
    letra = lambda v, *peso: ("Segoe UI", -px(v), *peso)
    tk.Frame(j, width=px(4), bg=cor).pack(side="left", fill="y")
    corpo = tk.Frame(j, bg=FUNDO)
    corpo.pack(side="left", padx=px(11), pady=px(8))
    topo = tk.Frame(corpo, bg=FUNDO)
    topo.pack(fill="x")
    tk.Label(topo, text=titulo, bg=FUNDO, fg=cor, font=letra(17, "bold"), justify="left", anchor="w", wraplength=px(largura - (70 if pe else 0))).pack(side="left")
    if pe:
        tk.Label(topo, text=pe, bg=FUNDO, fg=FRACO, font=letra(12)).pack(side="right", padx=(px(12), 0))
    for marca, texto in linhas:
        sinal, tom = MARCAS[marca]
        l = tk.Frame(corpo, bg=FUNDO)
        l.pack(fill="x", pady=(px(5 if marca else 1), 0))
        tk.Label(l, text=sinal, bg=FUNDO, fg=tom, font=("Segoe UI Symbol", -px(14)), width=2, anchor="nw", padx=0, pady=0).pack(side="left", anchor="n")
        tk.Label(l, text=texto, bg=FUNDO, fg=tom if marca == "boss" else TEXTO if marca else "#cfc7b8", font=letra(15, *(["bold"] if marca == "boss" else [])),
                 justify="left", anchor="w", wraplength=px(largura - 26), pady=0).pack(side="left", fill="x")
    j.update_idletasks()


def sitio(lugar, cidade, jogo, larg, alt):
    """Onde pôr o lembrete, longe do que o jogo desenha: mapa em cima à direita, vida e skills em baixo, boss em cima ao centro."""
    x, y, w, h = jogo
    if cidade and lugar in ("esquerda", "direita"):  # o stash, os vendedores e o inventário abrem dos lados
        lugar = "cima"
    if lugar == "esquerda":
        return x + round(h * .012), y + round(h * .24)
    if lugar == "direita":
        return x + w - larg - round(h * .012), y + round(h * .46)
    return x + (w - larg) // 2, y + (round(h * .09) if lugar == "cima" else round(h * .82) - alt)


def avisos(app):
    import tkinter as tk
    u32.SetProcessDPIAware()
    raiz = tk.Tk()
    raiz.withdraw()
    j, fixo = nova_janela(tk, raiz, .94), nova_janela(tk, raiz, .86)
    estado = {"fim": 0.0, "sozinho": False, "pintado": None, "visto": 0.0, "baixo": 0}
    fila = []

    def ecra():
        return area(app.janela_jogo) or (0, 0, raiz.winfo_screenwidth(), raiz.winfo_screenheight())

    def lembrete():
        """O cartão da zona: só com o jogo à frente, e desaparece com a tecla de esconder."""
        agora, demo = time.time(), time.time() < app.demo_ate
        c = app.cartao or demo and {"titulo": tr("Exemplo"), "cidade": False, "linhas": [["ir", tr("É aqui que fica o lembrete de cada zona.")]]}
        a_frente = app.janela_jogo and u32.GetForegroundWindow() == app.janela_jogo
        breve = app.cfg["lembrete"] == "breve" and agora - app.cartao_desde > BREVE
        if not c or not demo and (not a_frente or app.escondido or breve):
            fixo.withdraw()
            estado.update(pintado=None, baixo=0)
            return
        jogo = ecra()
        como = (repr(c), jogo, app.cfg["lugar"], app.cfg["esconder"])
        if como != estado["pintado"]:
            estado["pintado"] = como
            tecla = app.cfg["esconder"]
            pintar(tk, fixo, c["titulo"], c["linhas"], "#7cc7b2" if c["cidade"] else "#e6c36a", jogo[3] / 1080, 320, tr("{x} esconde", x=tecla) if tecla else "")
            x, y = sitio(app.cfg["lugar"], c["cidade"], jogo, fixo.winfo_reqwidth(), fixo.winfo_reqheight())
            fixo.geometry(f"+{x}+{y}")
            fixo.deiconify()
            fixo.attributes("-topmost", True)
            em_cima = c["cidade"] and app.cfg["lugar"] != "baixo" or app.cfg["lugar"] == "cima"
            estado["baixo"] = y + fixo.winfo_reqheight() + 8 if em_cima else 0  # os avisos ficam por baixo dele

    def passo():
        try:
            while True:
                fila.append(app.avisos.get_nowait())
        except queue.Empty:
            pass
        if time.time() - estado["visto"] > .3:
            estado["visto"] = time.time()
            lembrete()
        # a resposta a um clique (até 6 s) aparece logo; os avisos longos esperam a sua vez
        prox = next((x for x in reversed(fila) if x[3] <= 6), None)
        if prox:
            fila[:] = [x for x in fila if x[3] > 6]
        elif fila and time.time() >= estado["fim"]:
            prox = fila.pop(0)
        if prox:
            t, linhas, cor, seg = prox
            jogo = ecra()
            pintar(tk, j, t, [["", x] for x in linhas], cor, jogo[3] / 1080, 460)
            j.geometry(f"+{jogo[0] + (jogo[2] - j.winfo_reqwidth()) // 2}+{estado['baixo'] or jogo[1] + round(jogo[3] * .09)}")
            j.deiconify()
            j.attributes("-topmost", True)
            estado["fim"] = time.time() + seg
        elif time.time() >= estado["fim"]:
            j.withdraw()
        # sem a janela gasta muito menos memória: enquanto o jogo estiver aberto, os avisos continuam
        sozinho = bool(app.sem_clientes_desde and not app.clientes and time.time() - app.sem_clientes_desde > 8)
        if sozinho and not estado["sozinho"] and app.jogo_aberto():
            app.avisar(tr("Continuo aqui"), [tr("Fechaste a janela, mas os avisos continuam. Fecho-me com o jogo.")], "#7cc7b2", 7)
        estado["sozinho"] = sozinho
        fechou = app.sair or sozinho and not app.jogo_aberto()
        if fechou:
            raiz.destroy()
        else:
            raiz.after(60, passo)

    passo()
    raiz.mainloop()
