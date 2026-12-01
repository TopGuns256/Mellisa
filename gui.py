import random
import re
import secrets
import string
import tkinter as tk
from datetime import datetime
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from core import load_profile, read_lines, write_lines
from features.chat import REPLIES, FALLBACKS
from features.jokes import JOKES

NAME = "Mellisa AI Assistant"
profile = load_profile()
user = profile.get("name", "friend")


def reply(text):
    clean = " " + re.sub(r"[^a-z ]", "", text.lower()) + " "
    for keys, answers in REPLIES.items():
        if any(f" {k} " in clean for k in keys):
            return random.choice(answers).format(user=user)
    return random.choice(FALLBACKS)


class ChatTab(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self.log = ScrolledText(self, state="disabled", wrap="word")
        self.log.pack(fill="both", expand=True, padx=8, pady=8)
        row = ttk.Frame(self)
        row.pack(fill="x", padx=8, pady=(0, 8))
        self.entry = ttk.Entry(row)
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda e: self.send())
        ttk.Button(row, text="Send", command=self.send).pack(side="left", padx=(6, 0))
        self.say(NAME, f"Hello {user}! How can I help?")

    def say(self, who, text):
        self.log.config(state="normal")
        self.log.insert("end", f"{who}: {text}\n")
        self.log.config(state="disabled")
        self.log.see("end")

    def send(self):
        text = self.entry.get().strip()
        if text:
            self.entry.delete(0, "end")
            self.say(user, text)
            self.say(NAME, reply(text))


class ListTab(ttk.Frame):
    def __init__(self, parent, filename, add_label):
        super().__init__(parent)
        self.filename = filename
        self.box = tk.Listbox(self)
        self.box.pack(fill="both", expand=True, padx=8, pady=8)
        row = ttk.Frame(self)
        row.pack(fill="x", padx=8, pady=(0, 8))
        self.entry = ttk.Entry(row)
        self.entry.pack(side="left", fill="x", expand=True)
        self.entry.bind("<Return>", lambda e: self.add())
        ttk.Button(row, text=add_label, command=self.add).pack(side="left", padx=(6, 0))
        ttk.Button(row, text="Delete selected", command=self.delete).pack(side="left", padx=(6, 0))
        self.refresh()

    def refresh(self):
        self.box.delete(0, "end")
        for line in read_lines(self.filename):
            self.box.insert("end", line)

    def add(self):
        text = self.entry.get().strip()
        if text:
            write_lines(self.filename, read_lines(self.filename) + [text])
            self.entry.delete(0, "end")
            self.refresh()

    def delete(self):
        sel = self.box.curselection()
        if sel:
            lines = read_lines(self.filename)
            lines.pop(sel[0])
            write_lines(self.filename, lines)
            self.refresh()


class ToolsTab(ttk.Frame):
    def __init__(self, parent):
        super().__init__(parent)
        self.out = tk.StringVar(value="Pick a tool.")
        ttk.Label(self, textvariable=self.out, wraplength=600,
                  font=("Segoe UI", 12)).pack(padx=12, pady=16)
        for label, fn in (("Time and date", self.show_time),
                          ("Joke", self.show_joke),
                          ("Password", self.show_password)):
            ttk.Button(self, text=label, command=fn).pack(pady=4)

    def show_time(self):
        self.out.set(datetime.now().strftime("%A, %d %B %Y, %H:%M"))

    def show_joke(self):
        self.out.set(random.choice(JOKES))

    def show_password(self):
        chars = string.ascii_letters + string.digits + "!@#$%^&*-_"
        self.out.set("".join(secrets.choice(chars) for _ in range(16)))


root = tk.Tk()
root.title(NAME)
root.geometry("700x500")
tabs = ttk.Notebook(root)
tabs.pack(fill="both", expand=True)
tabs.add(ChatTab(tabs), text="Chat")
tabs.add(ListTab(tabs, "notes.txt", "Add note"), text="Notes")
tabs.add(ListTab(tabs, "todos.txt", "Add task"), text="To-do")
tabs.add(ToolsTab(tabs), text="Tools")
root.mainloop()
