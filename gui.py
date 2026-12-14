import builtins
import json
import re
import ctypes
import importlib
import pkgutil
import queue
import sys
import threading
import time
from datetime import date, timedelta

import webview

import features
from core import THEMES, load_config, load_profile, read_lines
from features import reminders

DEFAULT_PINNED = ["chat", "briefing", "notes", "todos", "reminders",
                  "launcher", "listen", "voice"]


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


class Api:
    # names starting with _ are hidden from JS
    def __init__(self, mods):
        self._mods = mods
        self._profile = load_profile()
        self._out_q = queue.Queue()
        self._in_q = queue.Queue()
        self._thread = None
        self._sess = None
        self._hlock = threading.Lock()
        self._depth = 0
        self._cur = ""
        self._real_stdout = sys.stdout
        self._real_input = builtins.input
        threading.Thread(target=self._reminder_loop, daemon=True).start()

    # ---------- data for the page
    def get_state(self):
        cfg = load_config()
        t = THEMES.get(cfg["theme"], THEMES["dark"])
        pinned = cfg.get("pinned", DEFAULT_PINNED)
        sub = ("customize", "effect", "icon", "look", "voice", "account")
        mine = lambda m: any(x in key(m) for x in sub) and key(m) != "settings"
        shown = [m for m in self._mods if (key(m) in pinned or key(m) == "settings") and not mine(m)]
        hidden = [m for m in self._mods if m not in shown and not mine(m)]
        return {
            "name": cfg["ai_name"], "tagline": cfg.get("tagline", "Your personal AI"),
            "accent": cfg["accent"], "font": cfg["font"], "size": int(cfg["font_size"]),
            "bg": t["bg"], "fg": t["fg"], "panel": t["panel"],
            "splash": cfg.get("splash", True),
            "shown": [{"k": key(m), "l": m.LABEL} for m in shown],
            "hidden": [{"k": key(m), "l": m.LABEL} for m in hidden],
        }

    def greet(self):
        from datetime import datetime
        h = datetime.now().hour
        g = ("Good morning" if 5 <= h < 12 else "Good afternoon" if 12 <= h < 17
             else "Good evening" if 17 <= h < 22 else "Hello")
        p, name = self._profile, ""
        if isinstance(p, dict):
            name = p.get("name") or next(
                (str(v) for k, v in p.items() if "name" in str(k).lower() and v), "")
        elif isinstance(p, str):
            name = p
        ai = load_config()["ai_name"]
        return f"{g}{', ' + str(name) if name else ''}! {ai} here. How can I help you?\n"

    # ---------- history
    def _hfile(self):
        import core
        return core.DATA / "history.json"

    def _hload(self):
        try:
            return json.loads(self._hfile().read_text(encoding="utf-8"))
        except Exception:
            return []

    def _new_sess(self):
        self._sess = {"id": int(time.time()), "date": time.strftime("%d %b %Y, %H:%M"),
                      "title": "New chat", "messages": []}

    def _rec(self, role, text):
        s = self._sess
        if s is None or not text:
            return
        if role == "ai" and text.strip().startswith("==="):
            return
        m = s["messages"]
        if m and m[-1]["r"] == role:
            m[-1]["t"] = (m[-1]["t"] + text)[:6000]
        else:
            m.append({"r": role, "t": text[:6000]})

    def _title(self, msgs):
        stop = set("hi hello hey good morning afternoon evening night the a an is are was can you "
                   "please me my i to of and what tell how do does it in on for with mellisa "
                   "melissa about some want would like could let lets ok okay yes no thanks "
                   "thank exit quit bye there just now".split())
        for m in msgs:
            if m["r"] != "you":
                continue
            words = [w for w in re.findall(r"[A-Za-z0-9']+", m["t"]) if w.lower() not in stop]
            if len(words) >= 2 or (words and len(words[0]) > 4):
                t = " ".join(words[:5])
                return t[:1].upper() + t[1:]
        return "Chat on " + time.strftime("%d %b")

    def _save_sess(self):
        s = self._sess
        if not s or not any(m["r"] == "you" for m in s["messages"]):
            return
        with self._hlock:
            s["title"] = self._title(s["messages"])
            data = [c for c in self._hload() if c["id"] != s["id"]] + [s]
            try:
                self._hfile().write_text(json.dumps(data[-200:], ensure_ascii=False),
                                         encoding="utf-8")
            except Exception:
                pass

    def get_history(self):
        return [{"id": c["id"], "title": c["title"], "date": c["date"],
                 "n": len(c["messages"])} for c in reversed(self._hload())]

    def get_chat(self, cid):
        return next((c for c in self._hload() if c["id"] == cid),
                    {"title": "", "messages": []})

    def delete_chat(self, cid):
        with self._hlock:
            data = [c for c in self._hload() if c["id"] != cid]
            self._hfile().write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    def get_charts(self):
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
        try:
            from features import habits
            streaks = sorted(((n, habits.streak(d)) for n, d in habits.load().items()),
                             key=lambda p: -p[1])[:6]
        except Exception:
            streaks = []
        counts = [("To-dos", len(read_lines("todos.txt"))),
                  ("Notes", len(read_lines("notes.txt"))),
                  ("Remind", len(read_lines("reminders.txt"))),
                  ("Cards", len(read_lines("flashcards.txt")))]
        return [
            {"t": f"Spending, last 14 days ({sum(spend):g})",
             "l": [d.strftime("%d") for d in days], "v": spend},
            {"t": "Habit streaks (days)",
             "l": [n[:6] for n, _ in streaks], "v": [s for _, s in streaks]},
            {"t": "Open items", "l": [c[0] for c in counts], "v": [c[1] for c in counts]},
        ]

    def poll(self):
        items = []
        try:
            while True:
                it = list(self._out_q.get_nowait())
                if it[0] == "text":
                    self._rec("ai", it[1])
                elif it[0] == "ask":
                    self._save_sess()
                elif it[0] == "done":
                    self._save_sess()
                    self._sess = None
                items.append(it)
        except queue.Empty:
            pass
        return items

    # ---------- running features
    def start(self, k):
        if self._thread and self._thread.is_alive():
            self._out_q.put(("text", "\n(Something is still running. Press Stop first.)\n"))
            return
        mod = next((m for m in self._mods if key(m) == k), None)
        if not mod:
            return
        while not self._in_q.empty():
            self._in_q.get_nowait()
        self._out_q.put(("text", f"\n=== {mod.LABEL} ===\n"))
        self._out_q.put(("start",))
        if k == "chat":
            self._new_sess()
        self._thread = threading.Thread(target=self._worker, args=(mod,), daemon=True)
        self._thread.start()

    def _worker(self, mod):
        sys.stdout = Writer(self._out_q)
        self._cur = key(mod)
        self._depth = 0
        builtins.input = self._gui_input
        try:
            mod.run(self._profile)
        except KeyboardInterrupt:
            print("\n(stopped)")
        except Exception as e:
            print(f"\n(error: {e})")
        finally:
            sys.stdout = self._real_stdout
            builtins.input = self._real_input
            self._out_q.put(("done",))
            if getattr(mod, "CHANGES_LOOK", False):
                self._out_q.put(("theme",))

    def _gui_input(self, prompt=""):
        while True:
            text = self._ask(prompt)
            if self._depth == 0 and self._cur == "chat":
                mod = self._route(text)
                if mod:
                    self._run_inline(mod)
                    prompt = ""
                    continue
            return text

    def _ask(self, prompt=""):
        if prompt:
            print(prompt, end="")
        self._out_q.put(("ask",))
        while True:
            try:
                return self._in_q.get(timeout=0.1)
            except queue.Empty:
                continue

    def _route(self, text):
        import re
        w = re.findall(r"[a-z0-9]+", text.lower())
        verbs = {"open", "launch", "start", "run", "use", "show", "load", "go"}
        skip = verbs | {"the", "a", "an", "my", "to", "me", "please", "can", "you", "feature"}
        if not w or w[0] not in verbs:
            return None
        alias = {"app": ["launcher"], "apps": ["launcher"], "application": ["launcher"],
                 "program": ["launcher"], "calculator": ["calc"], "calculation": ["calc"],
                 "unit": ["convert"], "units": ["convert"], "file": ["finder", "file"],
                 "files": ["finder", "file"], "spending": ["expense"], "money": ["expense"]}
        toks = []
        for t in w:
            if t not in skip:
                toks += [t] + alias.get(t, [])
        if not toks:
            return None
        best, score = None, 0
        for m in self._mods:
            k = key(m)
            if k in ("chat",):
                continue
            words = set(k.split("_") + re.findall(r"[a-z0-9]+", m.LABEL.lower()))
            sc = sum(1 for t in toks for x in words
                     if len(t) >= 3 and len(x) >= 3 and (t.startswith(x) or x.startswith(t)))
            if sc > score:
                best, score = m, sc
        return best

    def _run_inline(self, mod):
        self._depth += 1
        print(f"\n=== {mod.LABEL} ===")
        try:
            mod.run(self._profile)
        except KeyboardInterrupt:
            print("\n(stopped)")
        except Exception as e:
            print(f"\n(error: {e})")
        finally:
            self._depth -= 1
        print("\n(back to chat)")

    def submit(self, text):
        if self._sess is not None:
            self._rec("you", text)
            self._save_sess()
        self._in_q.put(text)

    def stop(self):
        t = self._thread
        if t and t.is_alive():
            ctypes.pythonapi.PyThreadState_SetAsyncExc(
                ctypes.c_ulong(t.ident), ctypes.py_object(KeyboardInterrupt))

    def edit_dashboard(self):
        self.start("customize_dashboard")

    def upload(self, kind="file"):
        try:
            from features import uploads
            try:
                dlg = webview.FileDialog.OPEN
            except AttributeError:
                dlg = webview.OPEN_DIALOG
            if kind == "photo":
                types = ("Photos (*.png;*.jpg;*.jpeg;*.webp;*.bmp)",)
            else:
                types = ("Documents (*.txt;*.md;*.csv;*.docx;*.pdf)", "All files (*.*)")
            r = webview.windows[0].create_file_dialog(dlg, allow_multiple=False, file_types=types)
            if not r:
                return
            dest = uploads.add(r[0])
            self._out_q.put(("text", f"\n(Uploaded: {dest.name})\n"))
            if self._cur == "chat" and self._depth == 0 and self._thread and self._thread.is_alive():
                self._in_q.put("open uploads")
        except Exception as e:
            self._out_q.put(("text", f"\n(upload error: {e})\n"))

    # ---------- optional accounts
    def acct_status(self):
        from features import accounts
        return accounts.current_user

    def acct_login(self, email, pw):
        from features import accounts
        return accounts.login(email, pw)

    def acct_signup(self, email, pw):
        from features import accounts
        r = accounts.signup(email, pw)
        if r == "Account created.":
            r += " " + accounts.login(email, pw)
        return r

    def acct_logout(self):
        from features import accounts
        return accounts.logout()

    def _reminder_loop(self):
        while True:
            time.sleep(15)
            if self._thread and self._thread.is_alive():
                continue
            old = sys.stdout
            sys.stdout = Writer(self._out_q)
            try:
                reminders.check_due()
            except Exception:
                pass
            finally:
                sys.stdout = old


HTML = r'''<!doctype html><meta charset="utf-8"><title>Mellisa</title>
<style>
:root{--bg:#1e1e2e;--fg:#e6e6e6;--panel:#2a2a3c;--accent:#4f8cff;--font:"Segoe UI";--size:14px}
*{box-sizing:border-box}
html,body{margin:0;height:100%;overflow:hidden}
body{font-family:var(--font),system-ui,sans-serif;font-size:var(--size);color:var(--fg);padding:14px;display:flex;gap:14px;
background:
 radial-gradient(circle at 12% 18%,var(--accent) 0,transparent 38%),
 radial-gradient(circle at 88% 12%,color-mix(in srgb,var(--accent) 40%,#ff5fa2) 0,transparent 42%),
 radial-gradient(circle at 70% 92%,color-mix(in srgb,var(--accent) 40%,#35e0b0) 0,transparent 45%),
 var(--bg)}
.glass{background:linear-gradient(135deg,color-mix(in srgb,var(--fg) 8%,transparent),color-mix(in srgb,var(--fg) 1%,transparent));
 backdrop-filter:blur(4px) saturate(150%);-webkit-backdrop-filter:blur(4px) saturate(150%);
 border:1px solid color-mix(in srgb,var(--fg) 30%,transparent);border-radius:26px;
 box-shadow:inset 0 1px 0 color-mix(in srgb,var(--fg) 55%,transparent),inset 0 -1px 0 color-mix(in srgb,var(--fg) 10%,transparent),0 12px 40px rgba(0,0,0,.35)}
#side{width:270px;padding:16px;display:flex;flex-direction:column;gap:10px}
#head{display:flex;align-items:center;gap:12px}
#title{font-size:1.5em;font-weight:700}
#tiles{flex:1;overflow-y:auto;display:flex;flex-direction:column;gap:8px;padding:2px}
#tiles::-webkit-scrollbar,#con::-webkit-scrollbar{width:6px}
#tiles::-webkit-scrollbar-thumb,#con::-webkit-scrollbar-thumb{background:color-mix(in srgb,var(--fg) 30%,transparent);border-radius:9px}
button,select{font:inherit;color:inherit;cursor:pointer;border:1px solid color-mix(in srgb,var(--fg) 28%,transparent);
 background:color-mix(in srgb,var(--fg) 10%,transparent);border-radius:16px;padding:11px 14px;text-align:left;
 transition:transform .15s,background .15s;backdrop-filter:blur(2px)}
button:hover,select:hover{background:color-mix(in srgb,var(--accent) 55%,transparent)}
button:active{transform:scale(.96)}
select option{background:var(--panel);color:var(--fg)}
.row{display:flex;gap:8px}.row button{flex:1;text-align:center}
#right{flex:1;display:flex;flex-direction:column;gap:14px;min-width:0}
#charts{display:flex;gap:14px;height:210px}
.chart{flex:1;padding:12px 14px;display:flex;flex-direction:column;min-width:0}
.chart h4{margin:0 0 8px;font-size:.95em}
.bars{flex:1;display:flex;align-items:flex-end;gap:6px}
.bar{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:flex-end;height:100%;font-size:.7em;min-width:0}
.bar i{display:block;width:100%;max-width:44px;border-radius:8px 8px 3px 3px;background:linear-gradient(var(--accent),color-mix(in srgb,var(--accent) 50%,transparent));margin-top:2px}
.bar span{opacity:.85;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:100%}
.nodata{margin:auto;opacity:.7}
#work{flex:1;padding:16px;display:flex;flex-direction:column;gap:10px;min-height:0}
#con{flex:1;margin:0;overflow-y:auto;white-space:pre-wrap;word-wrap:break-word;font-family:Consolas,monospace;font-size:.95em;line-height:1.45}
#in{display:flex;gap:8px}
#in input{flex:1;font:inherit;color:inherit;padding:11px 16px;border-radius:16px;outline:none;
 border:1px solid color-mix(in srgb,var(--fg) 28%,transparent);background:color-mix(in srgb,var(--fg) 8%,transparent)}
#in input:disabled{opacity:.45}
#in button{text-align:center}
/* orb */
.orb{position:relative;width:56px;height:56px;border-radius:50%;display:grid;place-items:center;font-weight:700;font-size:24px;color:#fff;flex:none;
 background:radial-gradient(circle at 35% 30%,color-mix(in srgb,var(--accent) 40%,#fff),var(--accent) 55%,color-mix(in srgb,var(--accent) 50%,#000));
 box-shadow:0 0 24px color-mix(in srgb,var(--accent) 70%,transparent);animation:pulse 3s ease-in-out infinite}
.orb::after{content:"";position:absolute;inset:-7px;border-radius:50%;border:3px solid transparent}
.orb.busy{animation-duration:1s}
.orb.busy::after{border-top-color:#fff;animation:spin .9s linear infinite}
.orb.ask::after{border-color:color-mix(in srgb,var(--accent) 60%,#fff);animation:ping 1.2s ease-out infinite}
@keyframes pulse{50%{transform:scale(1.07)}}
@keyframes spin{to{transform:rotate(360deg)}}
@keyframes ping{from{transform:scale(.95);opacity:1}to{transform:scale(1.35);opacity:0}}
#splash{position:fixed;inset:0;display:flex;flex-direction:column;gap:14px;align-items:center;justify-content:center;
 background:var(--bg);z-index:9;transition:opacity .6s}
#splash .orb{width:110px;height:110px;font-size:50px}
#splash h1{margin:0}#splash p{margin:0;color:var(--accent)}
body{background:linear-gradient(135deg,#2b2b2b,#0d0d0d)!important}:root{--fg:#0b2a3a!important}body{background:radial-gradient(circle at 25% 20%,#fff 0,transparent 35%),radial-gradient(circle at 80% 80%,#d6f0fa 0,transparent 45%),linear-gradient(160deg,#eaf7fc,#b9e0ee)!important}.glass{background:linear-gradient(135deg,rgba(255,255,255,.35),rgba(255,255,255,.08))!important;backdrop-filter:blur(6px) saturate(130%);border:1px solid rgba(255,255,255,.85)!important;box-shadow:inset 0 1px 0 #fff,inset 0 -1px 0 rgba(255,255,255,.5),0 10px 30px rgba(40,90,120,.25)!important}button,select{background:rgba(255,255,255,.3)!important;border-color:rgba(255,255,255,.8)!important}#in input{background:rgba(255,255,255,.35)!important}#splash{background:#eaf7fc!important}select option{background:#eaf7fc!important;color:#0b2a3a!important}#hist{position:absolute;inset:0;z-index:5;padding:14px;display:flex;flex-direction:column;gap:10px;
 background:linear-gradient(135deg,color-mix(in srgb,var(--bg) 70%,transparent),color-mix(in srgb,var(--bg) 40%,transparent))!important}
.hh{display:flex;gap:10px;align-items:center}.hh input{flex:1;font:inherit;color:inherit;padding:9px 14px;border-radius:14px;outline:none;
 border:1px solid color-mix(in srgb,var(--fg) 28%,transparent);background:color-mix(in srgb,var(--fg) 8%,transparent)}
.hb{flex:1;display:flex;gap:12px;min-height:0}
#hl{width:34%;overflow-y:auto;display:flex;flex-direction:column;gap:6px}
#hl button{text-align:left}#hl small{opacity:.7}
#hv{flex:1;overflow-y:auto;white-space:pre-wrap;word-wrap:break-word;line-height:1.5}
#acct{display:none;position:fixed;inset:0;margin:auto;width:340px;height:fit-content;z-index:8;padding:20px;flex-direction:column;gap:10px;background:rgba(234,247,252,.93)!important}
#acct input{font:inherit;color:inherit;padding:10px 14px;border-radius:14px;outline:none;border:1px solid rgba(11,42,58,.3);background:rgba(255,255,255,.6)}
#acct small{opacity:.75}
#drop{display:none;position:absolute;right:26px;bottom:86px;pointer-events:none;filter:drop-shadow(0 4px 10px rgba(11,42,58,.25))}
#drop .water{animation:dfill 2.8s ease-in-out infinite}
#drop .wave{animation:dwave 1.1s linear infinite}
@keyframes dfill{0%{transform:translateY(80px)}85%,100%{transform:translateY(20px)}}
@keyframes dwave{to{transform:translateX(60px)}}
#plus{width:46px;flex:none;padding:0;text-align:center;font-size:1.6em;line-height:1;border-radius:50%}
#pmenu{display:none;position:absolute;left:16px;bottom:74px;z-index:7;padding:8px;flex-direction:column;gap:6px;background:rgba(234,247,252,.93)!important}
</style>
<div id="splash"><div class="orb busy" id="sorb"></div><h1 id="sname"></h1><p id="stag"></p></div>
<div id="side" class="glass">
 <div id="head"><div class="orb" id="orb"></div><div id="title"></div></div>
 <div id="tiles"></div>
 <select id="more"></select>
 <button id="abtn" onclick="showAcct()">Account</button>
 <button onclick="showHist()">History</button>
 <button onclick="pywebview.api.edit_dashboard()">Edit dashboard</button>
 <div class="row"><button onclick="pywebview.api.stop()">Stop</button><button onclick="clr()">Clear</button></div>
</div>
<div id="right">
 <div id="charts"></div>
 <div id="work" class="glass" style="position:relative">
  <div id="hist" class="glass" style="display:none">
   <div class="hh"><b>History</b><input id="hq" placeholder="Search chats..." oninput="loadHist()"><button onclick="hideHist()">Close</button></div>
   <div class="hb"><div id="hl"></div><div id="hv"><div class="nodata">Pick a chat</div></div></div>
  </div>
  <pre id="con"></pre>
  <div id="pmenu" class="glass"><button onclick="pick('photo')">Photo</button><button onclick="pick('file')">Files</button></div>
  <svg id="drop" viewBox="0 0 60 80" width="46" height="61">
   <defs><clipPath id="dc"><path d="M30 4C30 4 8 32 8 50a22 22 0 0 0 44 0C52 32 30 4 30 4Z"/></clipPath></defs>
   <path d="M30 4C30 4 8 32 8 50a22 22 0 0 0 44 0C52 32 30 4 30 4Z" fill="rgba(255,255,255,.25)"/>
   <g clip-path="url(#dc)"><g class="water"><g class="wave"><path d="M-60 0Q-45 -6 -30 0T0 0T30 0T60 0T90 0T120 0V90H-60Z" fill="#1e90ff" opacity=".85"/></g></g></g>
   <path d="M30 4C30 4 8 32 8 50a22 22 0 0 0 44 0C52 32 30 4 30 4Z" fill="none" stroke="var(--fg)" stroke-width="2.5" opacity=".6"/>
  </svg>
  <div id="in"><button id="plus" title="Upload file" onclick="plusMenu()">+</button><input id="inp" disabled autocomplete="off"><button onclick="send()">Send</button></div>
 </div>
</div>
<div id="acct" class="glass">
 <b>Account</b><small id="as"></small>
 <input id="ae" type="email" placeholder="Email" autocomplete="off">
 <input id="ap" type="password" placeholder="Password">
 <div class="row"><button onclick="acct('login')">Log in</button><button onclick="acct('signup')">Sign up</button></div>
 <div class="row"><button onclick="acct('logout')">Log out</button><button onclick="hideAcct()">Close</button></div>
 <small id="am"></small>
</div>
<script>
let S=null,buf='';
const $=id=>document.getElementById(id);
function applyState(){
 const r=document.documentElement.style;
 r.setProperty('--bg',S.bg);r.setProperty('--fg',S.fg);r.setProperty('--panel',S.panel);
 r.setProperty('--accent',S.accent);r.setProperty('--font','"'+S.font+'"');r.setProperty('--size',S.size+'px');
 document.title=S.name;
 const L=S.name[0].toUpperCase();
 $('orb').textContent=L;$('sorb').textContent=L;
 $('title').textContent=S.name;$('sname').textContent=S.name;$('stag').textContent=S.tagline;
 const t=$('tiles');t.innerHTML='';
 S.shown.forEach(m=>{const b=document.createElement('button');b.className='glass';b.style.borderRadius='16px';
  b.textContent=m.l;b.onclick=()=>pywebview.api.start(m.k);t.appendChild(b)});
 const mo=$('more');
 mo.style.display=S.hidden.length?'':'none';
 mo.innerHTML='<option value="">More features...</option>'+S.hidden.map(m=>`<option value="${m.k}">${m.l}</option>`).join('');
 mo.onchange=()=>{if(mo.value){pywebview.api.start(mo.value);mo.value=''}};
}
function write(text){
 text=text.replace(/\x07/g,'');
 if(text.includes('\r')){text=text.split('\r').pop();buf=buf.replace(/[^\n]*$/,'')}
 buf+=text;if(buf.length>200000)buf=buf.slice(-150000);
 const c=$('con');c.textContent=buf;c.scrollTop=c.scrollHeight;
}
function clr(){buf='';$('con').textContent=''}
function setOrb(s){$('orb').className='orb '+s;$('drop').style.display=s==='busy'?'block':'none'}
function send(){
 const i=$('inp');if(i.disabled)return;
 const v=i.value;i.value='';i.disabled=true;write(v+'\n');setOrb('busy');pywebview.api.submit(v);
}
async function charts(){
 const data=await pywebview.api.get_charts();
 const box=$('charts');box.innerHTML='';
 data.forEach(c=>{
  const d=document.createElement('div');d.className='chart glass';
  d.innerHTML='<h4></h4><div class="bars"></div>';d.querySelector('h4').textContent=c.t;
  const bars=d.querySelector('.bars'),mx=Math.max(0,...c.v);
  if(!c.v.length||mx<=0){bars.innerHTML='<div class="nodata">No data yet</div>'}
  else c.v.forEach((v,i)=>{
   const b=document.createElement('div');b.className='bar';
   b.innerHTML='<span></span><i></i><span></span>';
   const sp=b.querySelectorAll('span');sp[0].textContent=v>0?(+v.toFixed(2)):'';sp[1].textContent=c.l[i];
   b.querySelector('i').style.height=Math.max(2,(v/mx)*100*0.7)+'%';bars.appendChild(b)});
  box.appendChild(d)});
}
async function poll(){
 const items=await pywebview.api.poll();
 for(const it of items){
  if(it[0]==='text')write(it[1]);
  else if(it[0]==='start')setOrb('busy');
  else if(it[0]==='ask'){const i=$('inp');i.disabled=false;i.focus();setOrb('ask')}
  else if(it[0]==='done'){$('inp').disabled=true;setOrb('');charts()}
  else if(it[0]==='theme'){S=await pywebview.api.get_state();applyState()}
 }
}
async function loadHist(){
 const q=$('hq').value.toLowerCase();
 const list=await pywebview.api.get_history();
 const hl=$('hl');hl.innerHTML='';
 list.filter(c=>!q||c.title.toLowerCase().includes(q)).forEach(c=>{
  const b=document.createElement('button');
  b.innerHTML='<b></b><br><small></small>';
  b.querySelector('b').textContent=c.title;b.querySelector('small').textContent=c.date;
  b.onclick=()=>openChat(c.id);hl.appendChild(b)});
 if(!hl.children.length)hl.innerHTML='<div class="nodata">No chats yet</div>';
}
async function openChat(id){
 const c=await pywebview.api.get_chat(id);const v=$('hv');v.innerHTML='';
 const h=document.createElement('h3');h.textContent=c.title;v.appendChild(h);
 c.messages.forEach(m=>{const d=document.createElement('div');d.style.margin='6px 0';
  d.textContent=(m.r==='you'?'You: ':S.name+': ')+m.t.trim();v.appendChild(d)});
 const del=document.createElement('button');del.textContent='Delete this chat';
 del.onclick=async()=>{await pywebview.api.delete_chat(id);v.innerHTML='';loadHist()};v.appendChild(del);
}
async function refreshAcct(){
 const u=await pywebview.api.acct_status();
 $('as').textContent=u?'Signed in as '+u:'Using as guest (accounts are optional)';
 $('abtn').textContent=u?'Account: '+u.split('@')[0]:'Account';
}
function showAcct(){$('acct').style.display='flex';$('am').textContent='';refreshAcct();$('ae').focus()}
function hideAcct(){$('acct').style.display='none'}
async function acct(a){
 const e=$('ae').value,p=$('ap').value;let m;
 if(a==='login')m=await pywebview.api.acct_login(e,p);
 else if(a==='signup')m=await pywebview.api.acct_signup(e,p);
 else m=await pywebview.api.acct_logout();
 $('ap').value='';$('am').textContent=m;refreshAcct();
}
function plusMenu(){const m=$('pmenu');m.style.display=m.style.display==='flex'?'none':'flex'}
function pick(k){$('pmenu').style.display='none';try{pywebview.api.upload(k)}catch(e){write('\n(upload error: '+e+')\n')}}
function showHist(){$('hist').style.display='flex';loadHist()}
function hideHist(){$('hist').style.display='none'}
window.addEventListener('pywebviewready',async()=>{
 S=await pywebview.api.get_state();applyState();
 write(await pywebview.api.greet());pywebview.api.start('chat');
 charts();refreshAcct();$('ap').addEventListener('keydown',e=>{if(e.key==='Enter')acct('login')});setInterval(poll,100);
 $('inp').addEventListener('keydown',e=>{if(e.key==='Enter')send()});
 setTimeout(()=>{const s=$('splash');s.style.opacity=0;setTimeout(()=>s.remove(),650)},S.splash?1800:0);
});
</script>'''


if __name__ == "__main__":
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("mellisa.assistant")
    except Exception:
        pass
    api = Api(discover())
    webview.create_window(load_config()["ai_name"], html=HTML, js_api=api,
                          width=1180, height=720, min_size=(900, 560))
    webview.start()
    import os
    os._exit(0)




