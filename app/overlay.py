"""What appears on top of the game: short messages and the zone reminder.

These windows are only for looking: clicks go through to the game, and nothing here reads the screen.
"""
import queue
import time

from core import tr
from config import log_error
from windows import area, u32

BACKGROUND, TEXT, WEAK = "#17130f", "#e9e2d4", "#a79f91"
MARKS = {"go": ("➜", "#7cc7b2"), "bonus": ("★", "#e6c36a"), "boss": ("⚔", "#e0776a"), "point": ("●", "#7fd18b"),
          "risk": ("▲", "#e59a5e"), "todo": ("•", "#7cc7b2"), "": ("", WEAK)}
BRIEF = 20  # seconds the reminder stays, for those who don't want it always in view


def scale(height):
    """Text follows the game's height, but never gets too small to read at 720p."""
    return max(height / 1080, .85)


def new_window(tk, root, alpha):
    j = tk.Toplevel(root, bg=BACKGROUND)
    j.withdraw()
    j.overrideredirect(True)
    j.attributes("-topmost", True, "-alpha", alpha)
    j.update_idletasks()
    h = u32.GetParent(j.winfo_id()) or j.winfo_id()
    # clicks pass through, it never takes focus from the game, and it stays off the taskbar
    u32.SetWindowLongW(h, -20, u32.GetWindowLongW(h, -20) | 0x20 | 0x80 | 0x80000 | 0x08000000)
    return j


def paint(tk, j, title, lines, colour, scale, width_px, foot=""):
    """Draws a card: title, [mark, text] lines and a small note beside the title."""
    for x in j.winfo_children():
        x.destroy()
    px = lambda v: max(1, round(v * scale))
    letter = lambda v, *weight: ("Segoe UI", -px(v), *weight)
    tk.Frame(j, width=px(4), bg=colour).pack(side="left", fill="y")
    body_text = tk.Frame(j, bg=BACKGROUND)
    body_text.pack(side="left", padx=px(11), pady=px(8))
    top_tier = tk.Frame(body_text, bg=BACKGROUND)
    top_tier.pack(fill="x")
    tk.Label(top_tier, text=title, bg=BACKGROUND, fg=colour, font=letter(17, "bold"), justify="left", anchor="w", wraplength=px(width_px - (70 if foot else 0))).pack(side="left")
    if foot:
        tk.Label(top_tier, text=foot, bg=BACKGROUND, fg=WEAK, font=letter(12)).pack(side="right", padx=(px(12), 0))
    for mark, text in lines:
        sign, tone = MARKS[mark]
        l = tk.Frame(body_text, bg=BACKGROUND)
        l.pack(fill="x", pady=(px(5 if mark else 1), 0))
        tk.Label(l, text=sign, bg=BACKGROUND, fg=tone, font=("Segoe UI Symbol", -px(14)), width=2, anchor="nw", padx=0, pady=0).pack(side="left", anchor="n")
        tk.Label(l, text=text, bg=BACKGROUND, fg=tone if mark == "boss" else TEXT if mark else "#cfc7b8", font=letter(15, *(["bold"] if mark == "boss" else [])),
                 justify="left", anchor="w", wraplength=px(width_px - 26), pady=0).pack(side="left", fill="x")
    j.update_idletasks()


def spot(place, town, game, width, alt):
    """Where to put the reminder, away from what the game draws: map top right, life and skills at the bottom, boss bar top centre."""
    x, y, w, h = game
    if town and place in ("left", "right"):  # the stash, vendors and inventory open at the sides
        place = "top"
    if place == "left":
        return x + round(h * .012), y + round(h * .24)
    if place == "right":
        return x + w - width - round(h * .012), y + round(h * .46)
    return x + (w - width) // 2, y + (round(h * .09) if place == "top" else round(h * .82) - alt)


def messages(app):
    import tkinter as tk
    u32.SetProcessDPIAware()
    root = tk.Tk()
    root.withdraw()
    j, fixed_window = new_window(tk, root, .94), new_window(tk, root, .86)
    state = {"end_time": 0.0, "alone": False, "painted": None, "seen": 0.0, "bottom": 0}
    queue_of = []

    def screen():
        return area(app.game_window) or (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())

    def reminder():
        """The zone card: only with the game in front, and the hide key makes it go away."""
        now, demo = time.time(), time.time() < app.demo_until
        c = app.card or demo and {"title": tr("Example"), "town": False, "lines": [["go", tr("This is where each zone's reminder goes.")]]}
        in_front = app.game_window and u32.GetForegroundWindow() == app.game_window
        brief = app.cfg["reminder"] == "brief" and now - app.card_since > BRIEF
        if not c or not demo and (not in_front or app.hidden_card or brief):
            fixed_window.withdraw()
            state.update(painted=None, bottom=0)
            return
        game = screen()
        how = (repr(c), game, app.cfg["place"], app.cfg["hide_key"])
        if how != state["painted"]:
            state["painted"] = how
            key_name = app.cfg["hide_key"]
            paint(tk, fixed_window, c["title"], c["lines"], "#7cc7b2" if c["town"] else "#e6c36a", scale(game[3]), 320, tr("{x} hides", x=key_name) if key_name else "")
            x, y = spot(app.cfg["place"], c["town"], game, fixed_window.winfo_reqwidth(), fixed_window.winfo_reqheight())
            fixed_window.geometry(f"+{x}+{y}")
            fixed_window.deiconify()
            fixed_window.attributes("-topmost", True)
            on_top = c["town"] and app.cfg["place"] != "bottom" or app.cfg["place"] == "top"
            state["bottom"] = y + fixed_window.winfo_reqheight() + 8 if on_top else 0  # messages go below it

    def step():
        wait, alone = 60, False
        try:  # one bad message must not stop every message, nor "Close everything"
            try:
                while True:
                    queue_of.append(app.messages.get_nowait())
            except queue.Empty:
                pass
            if time.time() - state["seen"] > .3:
                state["seen"] = time.time()
                reminder()
            # the answer to a click (up to 6 s) shows at once; long messages wait their turn
            prox = next((x for x in reversed(queue_of) if x[3] <= 6), None)
            if prox:
                queue_of[:] = [x for x in queue_of if x[3] > 6]
            elif queue_of and time.time() >= state["end_time"]:
                prox = queue_of.pop(0)
            if prox:
                t, lines, colour, seconds_of = prox
                game = screen()
                paint(tk, j, t, [["", x] for x in lines], colour, scale(game[3]), 460)
                j.geometry(f"+{game[0] + (game[2] - j.winfo_reqwidth()) // 2}+{state["bottom"] or game[1] + round(game[3] * .09)}")
                j.deiconify()
                j.attributes("-topmost", True)
                state["end_time"] = time.time() + seconds_of
            elif time.time() >= state["end_time"]:
                j.withdraw()
            # without the window it uses far less memory: while the game is open, the messages go on
            alone = bool(app.no_clients_since and not app.clients and time.time() - app.no_clients_since > 8)
            if alone and not state["alone"] and app.game_open():
                app.notify(tr("Still here"), [tr("You closed the window, but the messages keep coming. I'll close when the game does.")], "#7cc7b2", 7)
            state["alone"] = alone
        except Exception:
            log_error()
            wait = 1000  # don't fill the log if it repeats
        closed = app.quit_app or alone and not app.game_open()
        if closed:
            root.destroy()
        else:
            root.after(wait, step)

    step()
    root.mainloop()
