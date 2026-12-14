import builtins
import ctypes
import importlib
import pkgutil
import queue
import sys
import threading
import tkinter as tk
from datetime import date, timedelta
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

import features
from core import DATA, THEMES, load_config, load_profile, read_lines
from features import reminders

DEFAULT_PINNED = ["chat", "briefing", "notes", "todos", "reminders",
                  "launcher", "listen", "voice"]
MORE_TEXT = "More features..."


def discover():
    found = []
    for info in pkgutil.iter_modules(features.__path__):
        try:
            mod = importlib.import_module(f"features.{info.name}")
        except Exception as e:
            print(f"Skipped {info.name}: {e}")
            continue
        if hasattr(mod, "LABEL") and hasattr(mod, "run"):
            found.append(mod)
    return sorted(found, key=lambda m: m.LABEL.lower())


def key(mod):
    return mod.__name__.split(".")[-1]


class Writer:
    def __init__(self, q):
        self.q = q

    def write(self, s):
        if s:
            self.q.put(("text", s))
        return len(s)

    def flush(self):
        pass


class Scrolled(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0)
        bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(
            self.win, width=e.width))
        self.canvas.configure(yscrollcommand=bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.canvas.bind_all("<MouseWheel>", self.wheel, add="+")

    def wheel(self, e):
        x, y = self.winfo_rootx(), self.winfo_rooty()
        if x <= e.x_root <= x + self.winfo_width() and y <= e.y_root <= y + self.winfo_height():
            self.canvas.yview_scroll(int(-e.delta / 120), "units")


class App:
    def __init__(self, root, mods):
        self.root = root
        self.mods = mods
        self.shown = []
        self.hidden = []
        self.profile = load_profile()
        self.out_q = queue.Queue()
        self.in_q = queue.Queue()
        self.thread = None
        self.chart_job = None
        self.real_stdout = sys.stdout
        self.real_input = builtins.input
        self.style = ttk.Style()
        root.geometry("1180x720")

        # ---- left dashboard
        side = ttk.Frame(root, width=260)
        side.pack(side="left", fill="y", padx=(10, 6), pady=10)
        side.pack_propagate(False)
        self.title_lbl = ttk.Label(side)
        self.title_lbl.pack(side="top", anchor="w", pady=(0, 8))
        ttk.Button(side, text="Clear", command=self.clear).pack(side="bottom", fill="x", pady=(4, 0))
        ttk.Button(side, text="Stop", command=self.stop).pack(side="bottom", fill="x", pady=(4, 0))
        ttk.Button(side, text="Edit dashboard", command=self.edit_dashboard).pack(side="bottom", fill="x", pady=(4, 0))
        self.more = ttk.Combobox(side, state="readonly")
        self.more.pack(side="bottom", fill="x", pady=(8, 0))
        self.more.bind("<<ComboboxSelected>>", self.start_more)
        self.side_scroll = Scrolled(side)
        self.side_scroll.pack(side="top", fill="both", expand=True)
        self.tiles = self.side_scroll.inner

        # ---- right: charts on top, workspace below
        right = ttk.Frame(root)
        right.pack(side="left", fill="both", expand=True, padx=(0, 10), pady=10)
        pane = ttk.PanedWindow(right, orient="vertical")
        pane.pack(fill="both", expand=True)
        charts = ttk.Frame(pane)
        work = ttk.Frame(pane)
        pane.add(charts, weight=2)
        pane.add(work, weight=3)

        self.charts = []
        for _ in range(3):
            c = tk.Canvas(charts, height=230, highlightthickness=0, bd=0)
            c.pack(side="left", fill="both", expand=True, padx=3)
            c.bind("<Configure>", lambda e: self.schedule_charts())
            self.charts.append(c)

        self.console = ScrolledText(work, state="disabled", wrap="word")
        self.console.pack(fill="both", expand=True, pady=(8, 0))
        row = ttk.Frame(work)
        row.pack(fill="x", pady=(6, 0))
        self.entry = ttk.Entry(row, state="disabled")
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda e: self.submit())
        ttk.Button(row, text="Send", command=self.submit).pack(side="left", padx=(6, 0))

        self.apply_theme()
        name = load_config()["ai_name"]
        self.write(f"{name}: Pick a feature on the left. It opens here.\n")
        self.poll()
        self.check_reminders()

    # ---- look
    def apply_theme(self):
        cfg = load_config()
        t = THEMES.get(cfg["theme"], THEMES["dark"])
        bg, fg, panel, accent = t["bg"], t["fg"], t["panel"], cfg["accent"]
        size = int(cfg["font_size"])
        font = (cfg["font"], size)
        self.root.title(cfg["ai_name"])
        self.apply_icon()
        self.root.configure(bg=bg)
        st = self.style
        st.theme_use("clam")
        st.configure(".", background=bg, foreground=fg)
        st.configure("TFrame", background=bg)
        st.configure("TLabel", background=bg, foreground=accent)
        st.configure("TButton", background=panel, foreground=fg, padding=6)
        st.map("TButton", background=[("active", accent)],
               foreground=[("active", "#ffffff")])
        st.configure("Side.TButton", background=panel, foreground=fg,
                     padding=(12, 10), font=font, anchor="w")
        st.map("Side.TButton", background=[("active", accent)],
               foreground=[("active", "#ffffff")])
        st.configure("TEntry", fieldbackground=panel, foreground=fg, insertcolor=fg)
        st.configure("TCombobox", fieldbackground=panel, background=panel,
                     foreground=fg, arrowcolor=fg)
        st.map("TCombobox", fieldbackground=[("readonly", panel)],
               foreground=[("readonly", fg)])
        self.root.option_add("*TCombobox*Listbox.background", panel)
        self.root.option_add("*TCombobox*Listbox.foreground", fg)
        self.root.option_add("*TCombobox*Listbox.selectBackground", accent)
        self.title_lbl.config(text=cfg["ai_name"], font=(cfg["font"], size + 6, "bold"))
        self.console.config(bg=panel, fg=fg, insertbackground=fg, font=font)
        self.side_scroll.canvas.config(bg=bg)
        for c in self.charts:
            c.config(bg=panel)
        self.build_tiles()
        self.schedule_charts()

    def apply_icon(self):
        name = load_config().get("icon")
        path = DATA / name if name else None
        if not path or not path.exists():
            return
        try:
            if path.suffix.lower() == ".ico":
                self.root.iconbitmap(str(path))
            else:
                self.icon = tk.PhotoImage(file=str(path))
                self.root.iconphoto(True, self.icon)
        except Exception as e:
            print(f"(icon error: {e})")

    def build_tiles(self):
        pinned = load_config().get("pinned", DEFAULT_PINNED)
        self.shown = [m for m in self.mods if key(m) in pinned]
        self.hidden = [m for m in self.mods if m not in self.shown]
        for w in self.tiles.winfo_children():
            w.destroy()
        for m in self.shown:
            ttk.Button(self.tiles, text=m.LABEL, style="Side.TButton",
                       command=lambda m=m: self.start(m)).pack(fill="x", pady=3)
        self.more.config(values=[m.LABEL for m in self.hidden])
        self.more.set(MORE_TEXT if self.hidden else "")

    # ---- charts
    def schedule_charts(self):
        if self.chart_job:
            self.root.after_cancel(self.chart_job)
        self.chart_job = self.root.after(150, self.redraw_charts)

    def draw_bars(self, canvas, title, labels, values, cfg):
        t = THEMES.get(cfg["theme"], THEMES["dark"])
        fg, accent = t["fg"], cfg["accent"]
        size = int(cfg["font_size"])
        small = (cfg["font"], max(8, size - 2))
        canvas.delete("all")
        w = max(canvas.winfo_width(), 200)
        h = max(canvas.winfo_height(), 140)
        canvas.create_text(10, 8, text=title, anchor="nw", fill=fg,
                           font=(cfg["font"], size, "bold"))
        if not values or max(values) <= 0:
            canvas.create_text(w / 2, h / 2, text="No data yet", fill=fg, font=small)
            return
        top, bottom, left, right = 48, h - 28, 12, w - 12
        slot = (right - left) / len(values)
        bw = slot * 0.6
        mx = max(values)
        for i, (lab, v) in enumerate(zip(labels, values)):
            x0 = left + i * slot + (slot - bw) / 2
            y0 = bottom - (bottom - top) * v / mx
            canvas.create_rectangle(x0, y0, x0 + bw, bottom, fill=accent, outline="")
            if v > 0:
                canvas.create_text(x0 + bw / 2, y0 - 2, text=f"{v:g}", anchor="s",
                                   fill=fg, font=small)
            canvas.create_text(x0 + bw / 2, bottom + 4, text=lab, anchor="n",
                               fill=fg, font=small)

    def redraw_charts(self):
        self.chart_job = None
        cfg = load_config()
        today = date.today()
        days = [today - timedelta(days=i) for i in range(13, -1, -1)]
        totals = {str(d): 0.0 for d in days}
        for line in read_lines("expenses.txt"):
            parts = line.split("|")
            if len(parts) >= 2 and parts[0] in totals:
                try:
                    totals[parts[0]] += float(parts[1])
                except ValueError:
                    pass
        spend = list(totals.values())
        self.draw_bars(self.charts[0], f"Spending, last 14 days ({sum(spend):g})",
                       [d.strftime("%d") for d in days], spend, cfg)
        try:
            from features import habits
            streaks = sorted(((n, habits.streak(d)) for n, d in habits.load().items()),
                             key=lambda p: -p[1])[:6]
        except Exception:
            streaks = []
        self.draw_bars(self.charts[1], "Habit streaks (days)",
                       [n[:6] for n, _ in streaks], [s for _, s in streaks], cfg)
        counts = [("To-dos", len(read_lines("todos.txt"))),
                  ("Notes", len(read_lines("notes.txt"))),
                  ("Remind", len(read_lines("reminders.txt"))),
                  ("Cards", len(read_lines("flashcards.txt")))]
        self.draw_bars(self.charts[2], "Open items",
                       [c[0] for c in counts], [c[1] for c in counts], cfg)

    # ---- console
    def write(self, text):
        text = text.replace("\a", "")
        self.console.config(state="normal")
        if "\r" in text:
            text = text.split("\r")[-1]
            self.console.delete("end-1c linestart", "end-1c")
        self.console.insert("end", text)
        self.console.see("end")
        self.console.config(state="disabled")

    def clear(self):
        self.console.config(state="normal")
        self.console.delete("1.0", "end")
        self.console.config(state="disabled")

    def poll(self):
        try:
            while True:
                item = self.out_q.get_nowait()
                if item[0] == "text":
                    self.write(item[1])
                elif item[0] == "ask":
                    self.entry.config(state="normal")
                    self.entry.focus()
                elif item[0] == "done":
                    self.entry.config(state="disabled")
                    self.schedule_charts()
                elif item[0] == "theme":
                    self.apply_theme()
        except queue.Empty:
            pass
        self.root.after(50, self.poll)

    def check_reminders(self):
        if not (self.thread and self.thread.is_alive()):
            old = sys.stdout
            sys.stdout = Writer(self.out_q)
            try:
                reminders.check_due()
            except Exception:
                pass
            finally:
                sys.stdout = old
        self.root.after(15000, self.check_reminders)

    # ---- running features
    def start_more(self, event=None):
        i = self.more.current()
        if 0 <= i < len(self.hidden):
            mod = self.hidden[i]
            self.more.set(MORE_TEXT)
            self.start(mod)

    def edit_dashboard(self):
        for m in self.mods:
            if key(m) == "customize_dashboard":
                self.start(m)
                return

    def start(self, mod):
        if self.thread and self.thread.is_alive():
            self.write("\n(Something is still running. Press Stop first.)\n")
            return
        while not self.in_q.empty():
            self.in_q.get_nowait()
        self.write(f"\n=== {mod.LABEL} ===\n")
        self.thread = threading.Thread(target=self.worker, args=(mod,), daemon=True)
        self.thread.start()

    def worker(self, mod):
        sys.stdout = Writer(self.out_q)
        builtins.input = self.gui_input
        try:
            mod.run(self.profile)
        except KeyboardInterrupt:
            print("\n(stopped)")
        except Exception as e:
            print(f"\n(error: {e})")
        finally:
            sys.stdout = self.real_stdout
            builtins.input = self.real_input
            self.out_q.put(("done",))
            if getattr(mod, "CHANGES_LOOK", False):
                self.out_q.put(("theme",))

    def gui_input(self, prompt=""):
        if prompt:
            print(prompt, end="")
        self.out_q.put(("ask",))
        while True:
            try:
                return self.in_q.get(timeout=0.1)
            except queue.Empty:
                continue

    def submit(self):
        if str(self.entry.cget("state")) == "disabled":
            return
        text = self.entry.get()
        self.entry.delete(0, "end")
        self.entry.config(state="disabled")
        self.write(text + "\n")
        self.in_q.put(text)

    def stop(self):
        if self.thread and self.thread.is_alive():
            ctypes.pythonapi.PyThreadState_SetAsyncExc(
                ctypes.c_ulong(self.thread.ident), ctypes.py_object(KeyboardInterrupt))


if __name__ == "__main__":
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("mellisa.assistant")
    except Exception:
        pass
    mods = discover()
    root = tk.Tk()
    App(root, mods)
    root.mainloop()
