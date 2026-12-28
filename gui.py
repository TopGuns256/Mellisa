import sys, os
if sys.stdout is None: sys.stdout = open(os.devnull, 'w')
if sys.stderr is None: sys.stderr = open(os.devnull, 'w')
if sys.stdin is None: sys.stdin = open(os.devnull, 'r')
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
ONLINE_SNIPPET = '<style>\n#net-pill{position:fixed;top:10px;right:14px;z-index:99999;display:flex;align-items:center;gap:6px;padding:4px 10px;border-radius:999px;font:600 12px sans-serif;background:rgba(0,0,0,.45);color:#fff}\n#net-pill i{width:9px;height:9px;border-radius:50%;background:#888}\n#net-pill.on i{background:#22c55e;box-shadow:0 0 8px #22c55e}\ninput[type=email],input[placeholder*="mail" i]{color:#000!important;-webkit-text-fill-color:#000!important;background:#fff!important;caret-color:#000!important}input[type=password],input[placeholder*="pass" i]{color:#000!important;-webkit-text-fill-color:#000!important;background:#fff!important;caret-color:#000!important}</style>\n<div id="net-pill" class="off"><i></i><span id="net-txt">Offline</span></div>\n<script>\n(function(){\n var p=document.getElementById(\'net-pill\'),t=document.getElementById(\'net-txt\');\n function set(on){p.className=on?\'on\':\'off\';t.textContent=on?\'Online\':\'Offline\';}\n function check(){\n  var c=new AbortController();var to=setTimeout(function(){c.abort()},5000);\n  fetch(\'https://www.gstatic.com/generate_204\',{mode:\'no-cors\',cache:\'no-store\',signal:c.signal})\n   .then(function(){clearTimeout(to);set(true)}).catch(function(){set(false)});\n }\n check();setInterval(check,10000);\n window.addEventListener(\'online\',check);\n window.addEventListener(\'offline\',function(){set(false)});\n})();\n</script>'

import features
from features import feature_toggles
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
        if hasattr(mod, "LABEL") and hasattr(mod, "run") and feature_toggles.is_on(info.name):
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
    def get_mode(self):
        return load_config().get('mode', 'dark')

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

    def get_weather(self):
        from features import weather
        return weather.card()

    def get_bg(self):
        import base64, os
        p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "bg.png")
        try:
            return "data:image/png;base64," + base64.b64encode(open(p, "rb").read()).decode()
        except Exception:
            return ""

    def get_trending(self, force=False):
        from features import trending
        return trending.fetch(force)

    def open_link(self, url):
        from features import trending
        return trending.open_link(url)

    def brief_start(self):
        from features import trending
        return trending.brief_start(self._profile)

    def brief_stop(self):
        from features import trending
        return trending.brief_stop()

    def brief_running(self):
        from features import trending
        return trending.brief_running()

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
:root{--bg:#1e1e2e;--fg:#e6e6e6;--panel:#2a2a3c;--accent:#b71119;--font:"Segoe UI";--size:14px}
*{box-sizing:border-box}
html,body{margin:0;height:100%;overflow:hidden}
body{font-family:var(--font),system-ui,sans-serif;font-size:var(--size);color:var(--fg);padding:14px;display:flex;gap:14px;
background:
 radial-gradient(circle at 12% 18%,var(--accent) 0,transparent 38%),
 radial-gradient(circle at 88% 12%,color-mix(in srgb,var(--accent) 40%,#ff5fa2) 0,transparent 42%),
 radial-gradient(circle at 70% 92%,color-mix(in srgb,var(--accent) 40%,#35e0b0) 0,transparent 45%),
 var(--bg)}
.glass{background:linear-gradient(135deg,color-mix(in srgb,var(--fg) 8%,transparent),color-mix(in srgb,var(--fg) 1%,transparent));
 x-off:blur(4px) saturate(150%);-webkit-x-off:blur(4px) saturate(150%);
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
 transition:transform .15s,background .15s;x-off:blur(2px)}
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
 box-shadow:0 0 24px color-mix(in srgb,var(--accent) 70%,transparent);animation:none}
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
body{background:linear-gradient(135deg,#2b2b2b,#0d0d0d)!important}:root{--fg:#110f0f!important}body{background:radial-gradient(circle at 25% 20%,#fff 0,transparent 35%),radial-gradient(circle at 80% 80%,#b41119 0,transparent 45%),linear-gradient(160deg,#eaf7fc,#ab1017)!important}.glass{background:linear-gradient(135deg,rgba(255,255,255,.35),rgba(255,255,255,.08))!important;x-off:blur(6px) saturate(130%);border:1px solid rgba(255,255,255,.85)!important;box-shadow:inset 0 1px 0 #fff,inset 0 -1px 0 rgba(255,255,255,.5),0 10px 30px rgba(36,32,32,.25)!important}button,select{background:rgba(255,255,255,.3)!important;border-color:rgba(255,255,255,.8)!important}#in input{background:rgba(255,255,255,.35)!important}#splash{background:#eaf7fc!important}select option{background:#eaf7fc!important;color:#110f0f!important}#hist{position:absolute;inset:0;z-index:5;padding:14px;display:flex;flex-direction:column;gap:10px;
 background:linear-gradient(135deg,color-mix(in srgb,var(--bg) 70%,transparent),color-mix(in srgb,var(--bg) 40%,transparent))!important}
.hh{display:flex;gap:10px;align-items:center}.hh input{flex:1;font:inherit;color:inherit;padding:9px 14px;border-radius:14px;outline:none;
 border:1px solid color-mix(in srgb,var(--fg) 28%,transparent);background:color-mix(in srgb,var(--fg) 8%,transparent)}
.hb{flex:1;display:flex;gap:12px;min-height:0}
#hl{width:34%;overflow-y:auto;display:flex;flex-direction:column;gap:6px}
#hl button{text-align:left}#hl small{opacity:.7}
#hv{flex:1;overflow-y:auto;white-space:pre-wrap;word-wrap:break-word;line-height:1.5}
#acct{display:none;position:fixed;inset:0;margin:auto;width:340px;height:fit-content;z-index:8;padding:20px;flex-direction:column;gap:10px;background:rgba(234,247,252,.93)!important}
#acct input{font:inherit;color:inherit;padding:10px 14px;border-radius:14px;outline:none;border:1px solid rgba(17,15,15,.3);background:rgba(255,255,255,.6)}
#acct small{opacity:.75}
#drop{display:none;position:absolute;right:26px;bottom:86px;pointer-events:none;filter:drop-shadow(0 4px 10px rgba(17,15,15,.25))}
#drop .water{animation:dfill 2.8s ease-in-out infinite}
#drop .wave{animation:dwave 1.1s linear infinite}
@keyframes dfill{0%{transform:translateY(80px)}85%,100%{transform:translateY(20px)}}
@keyframes dwave{to{transform:translateX(60px)}}
#plus{width:46px;flex:none;padding:0;text-align:center;font-size:1.6em;line-height:1;border-radius:50%}
#pmenu{display:none;position:absolute;left:16px;bottom:74px;z-index:7;padding:8px;flex-direction:column;gap:6px;background:rgba(234,247,252,.93)!important}
input[type=email],input[placeholder*="mail" i]{color:#000!important;-webkit-text-fill-color:#000!important;background:#fff!important;caret-color:#000!important}input[type=password],input[placeholder*="pass" i]{color:#000!important;-webkit-text-fill-color:#000!important;background:#fff!important;caret-color:#000!important}</style>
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
   <g clip-path="url(#dc)"><g class="water"><g class="wave"><path d="M-60 0Q-45 -6 -30 0T0 0T30 0T60 0T90 0T120 0V90H-60Z" fill="#b71119" opacity=".85"/></g></g></g>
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
 document.title=S.name;pywebview.api.get_mode().then(m=>{document.documentElement.dataset.mode=m;let s=$('modecss');if(!s){s=document.createElement('style');s.id='modecss';document.head.appendChild(s)}s.textContent="html[data-mode=light]{--fg:#1a1a1a!important;--panel:rgba(255,255,255,.6)!important}html[data-mode=light] body{text-shadow:none!important;color:#1a1a1a}html[data-mode=light] .glass{background:linear-gradient(135deg,rgba(255,255,255,.7),rgba(255,255,255,.4))!important;border:1px solid rgba(255,255,255,.9)!important;color:#1a1a1a!important}html[data-mode=light] button,html[data-mode=light] select{color:#1a1a1a!important;background:rgba(255,255,255,.55)!important}html[data-mode=light] #con{background:rgba(255,255,255,.5)!important}"});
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
 charts();refreshAcct();$('ap').addEventListener('keydown',e=>{if(e.key==='Enter')acct('login')});setInterval(function(){if(!document.hidden)poll()},500);
 $('inp').addEventListener('keydown',e=>{if(e.key==='Enter')send()});
 setTimeout(()=>{const s=$('splash');s.style.opacity=0;setTimeout(()=>s.remove(),650)},S.splash?1800:0);
});
</script><script>new Function(atob("KGZ1bmN0aW9uKCl7CmlmKHdpbmRvdy5fX3d4KXJldHVybjt3aW5kb3cuX193eD0xOwp2YXIgY3NzPWAKI3d4e3Bvc2l0aW9uOnJlbGF0aXZlO21hcmdpbjoxMHB4O3otaW5kZXg6MTtwYWRkaW5nOjE0cHggMTZweDtib3JkZXItcmFkaXVzOjIwcHg7Y29sb3I6I2ZmZjtvdmVyZmxvdzpoaWRkZW47Y3Vyc29yOnBvaW50ZXI7Ym94LXNoYWRvdzowIDhweCAzMHB4IHJnYmEoMCwwLDAsLjI1KTtib3JkZXI6MXB4IHNvbGlkIHJnYmEoMjU1LDI1NSwyNTUsLjQpO3RyYW5zaXRpb246YWxsIC40cztiYWNrZ3JvdW5kOmxpbmVhci1ncmFkaWVudCgxNjBkZWcsIzY2NywjOTlhKTt0ZXh0LXNoYWRvdzowIDFweCAzcHggcmdiYSgwLDAsMCwuMzUpfQojd3guYmlne3BhZGRpbmc6MjBweCAyMnB4fQojd3g+Kntwb3NpdGlvbjpyZWxhdGl2ZTt6LWluZGV4OjJ9CiN3eCAuZnh7cG9zaXRpb246YWJzb2x1dGU7aW5zZXQ6MDt6LWluZGV4OjE7cG9pbnRlci1ldmVudHM6bm9uZX0KI3d4IC5meCAqe3Bvc2l0aW9uOmFic29sdXRlfQojd3ggLnRvcHtkaXNwbGF5OmZsZXg7YWxpZ24taXRlbXM6Y2VudGVyO2dhcDoxMHB4fQojd3ggLmlje2ZvbnQtc2l6ZTozOHB4fQojd3ggLnR7Zm9udC1zaXplOjQwcHg7Zm9udC13ZWlnaHQ6MzAwfQojd3ggLmR7Zm9udC1zaXplOjE0cHh9CiN3eCAuY3tmb250LXNpemU6MTJweDtvcGFjaXR5Oi45O21hcmdpbi10b3A6NHB4fQojd3guYmlnIC5pY3tmb250LXNpemU6NjRweH0KI3d4LmJpZyAudHtmb250LXNpemU6NjBweH0KI3d4LmJpZyAuZHtmb250LXNpemU6MTdweH0KI3d4LmJpZyAuY3tmb250LXNpemU6MTRweH0KI3d4LmNsZWFyLmRheXtiYWNrZ3JvdW5kOmxpbmVhci1ncmFkaWVudCgxNjBkZWcsIzNhOGRkZSwjOGZkM2ZmKX0KI3d4LmNsZWFyLm5pZ2h0e2JhY2tncm91bmQ6bGluZWFyLWdyYWRpZW50KDE2MGRlZywjMGIxNDMwLCMyYjNhNmIpfQojd3guY2xvdWQuZGF5e2JhY2tncm91bmQ6bGluZWFyLWdyYWRpZW50KDE2MGRlZywjN2Y5M2E2LCNjOWQ1ZGYpfQojd3guY2xvdWQubmlnaHR7YmFja2dyb3VuZDpsaW5lYXItZ3JhZGllbnQoMTYwZGVnLCMxZjI4MzMsIzQ2NTI1Zil9CiN3eC5yYWlue2JhY2tncm91bmQ6bGluZWFyLWdyYWRpZW50KDE2MGRlZywjNDE1NjZiLCM3Zjk3YWIpfQojd3guc3Rvcm17YmFja2dyb3VuZDpsaW5lYXItZ3JhZGllbnQoMTYwZGVnLCMyMzJhMzUsIzUwNWE3Myl9CiN3eC5zbm93e2JhY2tncm91bmQ6bGluZWFyLWdyYWRpZW50KDE2MGRlZywjOWRiMGM0LCNlOGVlZjUpfQojd3guZm9ne2JhY2tncm91bmQ6bGluZWFyLWdyYWRpZW50KDE2MGRlZywjOGQ5NzlmLCNjZmQ1ZDkpfQojd3ggLnN1bnt3aWR0aDo5MHB4O2hlaWdodDo5MHB4O2JvcmRlci1yYWRpdXM6NTAlO3JpZ2h0Oi0yMHB4O3RvcDotMjBweDtiYWNrZ3JvdW5kOnJhZGlhbC1ncmFkaWVudChjaXJjbGUsI2ZmZjZiMCwjZmZkNTRhIDU1JSxyZ2JhKDI1NSwyMTMsNzQsMCkgNzIlKTthbmltYXRpb246d3hwIDRzIGVhc2UtaW4tb3V0IGluZmluaXRlfQpAa2V5ZnJhbWVzIHd4cHs1MCV7dHJhbnNmb3JtOnNjYWxlKDEuMTUpO29wYWNpdHk6Ljg1fX0KI3d4IC5zdGFye3dpZHRoOjNweDtoZWlnaHQ6M3B4O2JvcmRlci1yYWRpdXM6NTAlO2JhY2tncm91bmQ6I2ZmZjthbmltYXRpb246d3h0IDJzIGVhc2UtaW4tb3V0IGluZmluaXRlfQpAa2V5ZnJhbWVzIHd4dHs1MCV7b3BhY2l0eTouMTV9fQojd3ggLmNse3dpZHRoOjEyMHB4O2hlaWdodDo0NHB4O2JvcmRlci1yYWRpdXM6NDRweDtiYWNrZ3JvdW5kOnJnYmEoMjU1LDI1NSwyNTUsLjM1KTtmaWx0ZXI6Ymx1cig2cHgpO2FuaW1hdGlvbjp3eGMgMTRzIGxpbmVhciBpbmZpbml0ZX0KI3d4IC5jbC5he3RvcDoxMHB4O2xlZnQ6LTEzMHB4fQojd3ggLmNsLmJ7dG9wOjQ4cHg7bGVmdDotMTMwcHg7YW5pbWF0aW9uLWR1cmF0aW9uOjIwczthbmltYXRpb24tZGVsYXk6LThzO29wYWNpdHk6Ljd9CkBrZXlmcmFtZXMgd3hje3Rve3RyYW5zZm9ybTp0cmFuc2xhdGVYKDQ4MHB4KX19CiN3eCAucHt0b3A6LTIwcHg7d2lkdGg6MnB4O2hlaWdodDoxNHB4O2JhY2tncm91bmQ6cmdiYSgyNTUsMjU1LDI1NSwuNyk7YW5pbWF0aW9uOnd4ciAuOXMgbGluZWFyIGluZmluaXRlfQpAa2V5ZnJhbWVzIHd4cnt0b3t0cmFuc2Zvcm06dHJhbnNsYXRlWSgyNjBweCl9fQojd3guc25vdyAucHt3aWR0aDo1cHg7aGVpZ2h0OjVweDtib3JkZXItcmFkaXVzOjUwJTthbmltYXRpb24tbmFtZTp3eHN9CkBrZXlmcmFtZXMgd3hze3Rve3RyYW5zZm9ybTp0cmFuc2xhdGVZKDI2MHB4KSB0cmFuc2xhdGVYKDEycHgpfX0KI3d4IC5mbHtpbnNldDowO2JhY2tncm91bmQ6I2ZmZjtvcGFjaXR5OjA7YW5pbWF0aW9uOnd4ZiA1cyBpbmZpbml0ZX0KQGtleWZyYW1lcyB3eGZ7MCUsOTIlLDk2JSwxMDAle29wYWNpdHk6MH05NCV7b3BhY2l0eTouNX19CmA7CnZhciBzdD1kb2N1bWVudC5jcmVhdGVFbGVtZW50KCJzdHlsZSIpO3N0LnRleHRDb250ZW50PWNzcztkb2N1bWVudC5oZWFkLmFwcGVuZENoaWxkKHN0KTsKdmFyIGJveD1kb2N1bWVudC5jcmVhdGVFbGVtZW50KCJkaXYiKTtib3guaWQ9Ind4IjsKYm94LmlubmVySFRNTD0nPGRpdiBjbGFzcz0iZngiPjwvZGl2PjxkaXYgY2xhc3M9InRvcCI+PHNwYW4gY2xhc3M9ImljIj48L3NwYW4+PHNwYW4gY2xhc3M9InQiPi0tPC9zcGFuPjwvZGl2PjxkaXYgY2xhc3M9ImQiPkxvYWRpbmcgd2VhdGhlci4uLjwvZGl2PjxkaXYgY2xhc3M9ImMiPjwvZGl2Pic7CnZhciB0bD1kb2N1bWVudC5nZXRFbGVtZW50QnlJZCgidGlsZXMiKTtpZih0bCYmdGwucGFyZW50Tm9kZSl7dGwucGFyZW50Tm9kZS5pbnNlcnRCZWZvcmUoYm94LHRsKX1lbHNle2JveC5zdHlsZS5jc3NUZXh0PSJwb3NpdGlvbjpmaXhlZDtib3R0b206MTRweDtsZWZ0OjE0cHg7d2lkdGg6MjMwcHg7ei1pbmRleDo0MCI7ZG9jdW1lbnQuYm9keS5hcHBlbmRDaGlsZChib3gpfQpmdW5jdGlvbiBxKHMpe3JldHVybiBib3gucXVlcnlTZWxlY3RvcihzKX0KZnVuY3Rpb24gaWNvbih3KXt2YXIgaz13LmtpbmQ7CiBpZihrPT0iY2xlYXIiKXJldHVybiB3LmRheT8iXHUyNjAwXHVmZTBmIjoiXHVkODNjXHVkZjE5IjsKIGlmKGs9PSJjbG91ZCIpcmV0dXJuICh3LmNvZGU9PTImJncuZGF5KT8iXHUyNmM1IjoiXHUyNjAxXHVmZTBmIjsKIGlmKGs9PSJmb2ciKXJldHVybiAiXHVkODNjXHVkZjJiXHVmZTBmIjsKIGlmKGs9PSJzbm93IilyZXR1cm4gIlx1Mjc0NFx1ZmUwZiI7CiBpZihrPT0ic3Rvcm0iKXJldHVybiAiXHUyNmM4XHVmZTBmIjsKIHJldHVybiAiXHVkODNjXHVkZjI3XHVmZTBmIjt9CmZ1bmN0aW9uIHBhaW50KHcpewogaWYoIXd8fCF3Lm9rKXtxKCIuZCIpLnRleHRDb250ZW50PSh3JiZ3Lm1zZyl8fCJXZWF0aGVyIG9mZmxpbmUiO3JldHVybn0KIGJveC5jbGFzc05hbWU9KGJveC5jbGFzc0xpc3QuY29udGFpbnMoImJpZyIpPyJiaWcgIjoiIikrdy5raW5kKyh3LmRheT8iIGRheSI6IiBuaWdodCIpOwogcSgiLmljIikudGV4dENvbnRlbnQ9aWNvbih3KTsKIHEoIi50IikudGV4dENvbnRlbnQ9dy50ZW1wKyJcdTAwYjAiOwogcSgiLmQiKS50ZXh0Q29udGVudD13LmNpdHkrIiBcdTAwYjcgIit3LmRlc2M7CiBxKCIuYyIpLnRleHRDb250ZW50PSJGZWVscyAiK3cuZmVlbHMrIlx1MDBiMCBcdTAwYjcgSCAiK3cuaGkrIlx1MDBiMCBMICIrdy5sbysiXHUwMGIwIFx1MDBiNyBSYWluICIrdy5yYWluKyIlIFx1MDBiNyBXaW5kICIrdy53aW5kKyIga20vaCI7CiB2YXIgaD0iIixpLGs9dy5raW5kOwogaWYoaz09InJhaW4ifHxrPT0ic3Rvcm0iKXtmb3IoaT0wO2k8MjI7aSsrKWgrPSc8aSBjbGFzcz0icCIgc3R5bGU9ImxlZnQ6JysoTWF0aC5yYW5kb20oKSoxMDApKyclO2FuaW1hdGlvbi1kZWxheTotJysoTWF0aC5yYW5kb20oKSoyKSsnczthbmltYXRpb24tZHVyYXRpb246JysoMC42K01hdGgucmFuZG9tKCkqMC44KSsncyI+PC9pPid9CiBpZihrPT0ic25vdyIpe2ZvcihpPTA7aTwxODtpKyspaCs9JzxpIGNsYXNzPSJwIiBzdHlsZT0ibGVmdDonKyhNYXRoLnJhbmRvbSgpKjEwMCkrJyU7YW5pbWF0aW9uLWRlbGF5Oi0nKyhNYXRoLnJhbmRvbSgpKjQpKydzO2FuaW1hdGlvbi1kdXJhdGlvbjonKygyLjUrTWF0aC5yYW5kb20oKSoyKSsncyI+PC9pPid9CiBpZihrPT0iY2xlYXIiJiZ3LmRheSloPSc8aSBjbGFzcz0ic3VuIj48L2k+JzsKIGlmKGs9PSJjbGVhciImJiF3LmRheSl7Zm9yKGk9MDtpPDE0O2krKyloKz0nPGkgY2xhc3M9InN0YXIiIHN0eWxlPSJsZWZ0OicrKE1hdGgucmFuZG9tKCkqMTAwKSsnJTt0b3A6JysoTWF0aC5yYW5kb20oKSoxMDApKyclO2FuaW1hdGlvbi1kZWxheTotJysoTWF0aC5yYW5kb20oKSoyKSsncyI+PC9pPid9CiBpZihrPT0iY2xvdWQifHxrPT0icmFpbiJ8fGs9PSJzdG9ybSJ8fGs9PSJmb2ciKWgrPSc8aSBjbGFzcz0iY2wgYSI+PC9pPjxpIGNsYXNzPSJjbCBiIj48L2k+JzsKIGlmKGs9PSJzdG9ybSIpaCs9JzxpIGNsYXNzPSJmbCI+PC9pPic7CiBxKCIuZngiKS5pbm5lckhUTUw9aDt9CmZ1bmN0aW9uIGxvYWQoKXt0cnl7aWYod2luZG93LnB5d2VidmlldyYmcHl3ZWJ2aWV3LmFwaSYmcHl3ZWJ2aWV3LmFwaS5nZXRfd2VhdGhlcil7cHl3ZWJ2aWV3LmFwaS5nZXRfd2VhdGhlcigpLnRoZW4ocGFpbnQpfX1jYXRjaChlKXt9fQpib3gub25jbGljaz1mdW5jdGlvbigpe2JveC5jbGFzc0xpc3QudG9nZ2xlKCJiaWciKX07CndpbmRvdy5hZGRFdmVudExpc3RlbmVyKCJweXdlYnZpZXdyZWFkeSIsbG9hZCk7CnNldFRpbWVvdXQobG9hZCwxNTAwKTtzZXRUaW1lb3V0KGxvYWQsNTAwMCk7c2V0SW50ZXJ2YWwobG9hZCw5MDAwMDApOwp9KSgpOw=="))()</script><script>new Function(atob("KGZ1bmN0aW9uKCl7CmlmKHdpbmRvdy5fX2JsKXJldHVybjt3aW5kb3cuX19ibD0xOwp2YXIgc3Q9ZG9jdW1lbnQuY3JlYXRlRWxlbWVudCgic3R5bGUiKTsKc3QudGV4dENvbnRlbnQ9IiNiZ2FydHtwb3NpdGlvbjpmaXhlZDtpbnNldDowO3otaW5kZXg6MzA7cG9pbnRlci1ldmVudHM6bm9uZTttaXgtYmxlbmQtbW9kZTpzY3JlZW47b3BhY2l0eTouNTtiYWNrZ3JvdW5kLXBvc2l0aW9uOmNlbnRlcjtiYWNrZ3JvdW5kLXJlcGVhdDpuby1yZXBlYXQ7YmFja2dyb3VuZC1zaXplOmF1dG8gOTYlfSI7CmRvY3VtZW50LmhlYWQuYXBwZW5kQ2hpbGQoc3QpOwp2YXIgZD1kb2N1bWVudC5jcmVhdGVFbGVtZW50KCJkaXYiKTtkLmlkPSJiZ2FydCI7ZG9jdW1lbnQuYm9keS5hcHBlbmRDaGlsZChkKTsKZnVuY3Rpb24gZ28oKXt0cnl7aWYod2luZG93LnB5d2VidmlldyYmcHl3ZWJ2aWV3LmFwaSYmcHl3ZWJ2aWV3LmFwaS5nZXRfYmcpe3B5d2Vidmlldy5hcGkuZ2V0X2JnKCkudGhlbihmdW5jdGlvbih1KXtpZih1KWQuc3R5bGUuYmFja2dyb3VuZEltYWdlPSJ1cmwoIit1KyIpIn0pfX1jYXRjaChlKXt9fQp3aW5kb3cuYWRkRXZlbnRMaXN0ZW5lcigicHl3ZWJ2aWV3cmVhZHkiLGdvKTtzZXRUaW1lb3V0KGdvLDE1MDApO3NldFRpbWVvdXQoZ28sNTAwMCk7Cn0pKCk7"))()</script><script>new Function(atob("KGZ1bmN0aW9uKCl7CmlmKHdpbmRvdy5fX3RyKXJldHVybjt3aW5kb3cuX190cj0xOwp2YXIgY3NzPWAKI3Rye3BhZGRpbmc6MTBweCAxNHB4O2ZsZXg6bm9uZTtkaXNwbGF5OmZsZXg7ZmxleC1kaXJlY3Rpb246Y29sdW1uO2dhcDo2cHg7bWluLXdpZHRoOjB9CiN0ciAudGh7ZGlzcGxheTpmbGV4O2FsaWduLWl0ZW1zOmNlbnRlcjtnYXA6MTBweH0KI3RyIC50aCBie2N1cnNvcjpwb2ludGVyO3doaXRlLXNwYWNlOm5vd3JhcH0KI3RyIC50YWJze2Rpc3BsYXk6ZmxleDtnYXA6NHB4O2ZsZXgtd3JhcDp3cmFwO2ZsZXg6MX0KI3RyIC50YWJzIGl7Zm9udC1zdHlsZTpub3JtYWw7Y3Vyc29yOnBvaW50ZXI7cGFkZGluZzoycHggMTBweDtib3JkZXItcmFkaXVzOjEycHg7Zm9udC1zaXplOi44ZW07Ym9yZGVyOjFweCBzb2xpZCByZ2JhKDI1NSwyNTUsMjU1LC4yNSk7YmFja2dyb3VuZDpyZ2JhKDAsMCwwLC4yNSl9CiN0ciAudGFicyBpLm9ue2JhY2tncm91bmQ6I2IzMTIxYztib3JkZXItY29sb3I6I2UxMX0KI3RyIC50bXtmb250LXNpemU6LjdlbTtvcGFjaXR5Oi43O3doaXRlLXNwYWNlOm5vd3JhcDtjdXJzb3I6cG9pbnRlcn0KI3RyIC50a3tvdmVyZmxvdzpoaWRkZW47d2hpdGUtc3BhY2U6bm93cmFwO2JvcmRlci1yYWRpdXM6MTBweDtiYWNrZ3JvdW5kOnJnYmEoMCwwLDAsLjI4KTtwYWRkaW5nOjRweCAwfQojdHIgLnRraW57ZGlzcGxheTppbmxpbmUtYmxvY2s7YW5pbWF0aW9uOnRycyA0NXMgbGluZWFyIGluZmluaXRlfQojdHIgLnRraW46aG92ZXJ7YW5pbWF0aW9uLXBsYXktc3RhdGU6cGF1c2VkfQpAa2V5ZnJhbWVzIHRyc3t0b3t0cmFuc2Zvcm06dHJhbnNsYXRlWCgtNTAlKX19CiN0ciAudGtpbiBzcGFue2Rpc3BsYXk6aW5saW5lLWJsb2NrO21hcmdpbjowIDE2cHg7Zm9udC1zaXplOi44MmVtfQojdHIgLmJie2ZvbnQtc3R5bGU6bm9ybWFsO2N1cnNvcjpwb2ludGVyO3BhZGRpbmc6MnB4IDEwcHg7Ym9yZGVyLXJhZGl1czoxMnB4O2ZvbnQtc2l6ZTouOGVtO2JvcmRlcjoxcHggc29saWQgI2UxMTtiYWNrZ3JvdW5kOnJnYmEoMTc5LDE4LDI4LC4zNSk7d2hpdGUtc3BhY2U6bm93cmFwfQojdHIgLnVwe2NvbG9yOiMzNWQwN2Z9CiN0ciAuZG57Y29sb3I6I2ZmNWE1YX0KI3RyIC50bHttYXgtaGVpZ2h0OjEyOHB4O292ZXJmbG93LXk6YXV0b30KI3RyIC50bCBhe2Rpc3BsYXk6ZmxleDtnYXA6OHB4O3BhZGRpbmc6NHB4IDJweDtib3JkZXItYm90dG9tOjFweCBzb2xpZCByZ2JhKDI1NSwyNTUsMjU1LC4xKTtjdXJzb3I6cG9pbnRlcjtmb250LXNpemU6LjllbX0KI3RyIC50bCBhIHNwYW57d2hpdGUtc3BhY2U6bm93cmFwO292ZXJmbG93OmhpZGRlbjt0ZXh0LW92ZXJmbG93OmVsbGlwc2lzO2ZsZXg6MX0KI3RyIC50bCBhIHNtYWxse29wYWNpdHk6Ljc7d2hpdGUtc3BhY2U6bm93cmFwfQojdHIgLnRsIGEgc21hbGwudXAsI3RyIC50bCBhIHNtYWxsLmRue29wYWNpdHk6MX0KI3RyLm1pbiAudGwsI3RyLm1pbiAudGt7ZGlzcGxheTpub25lfQpgOwp2YXIgc3Q9ZG9jdW1lbnQuY3JlYXRlRWxlbWVudCgic3R5bGUiKTtzdC50ZXh0Q29udGVudD1jc3M7ZG9jdW1lbnQuaGVhZC5hcHBlbmRDaGlsZChzdCk7CmZ1bmN0aW9uIGVsKHQsYyx4KXt2YXIgZT1kb2N1bWVudC5jcmVhdGVFbGVtZW50KHQpO2lmKGMpZS5jbGFzc05hbWU9YztpZih4IT1udWxsKWUudGV4dENvbnRlbnQ9eDtyZXR1cm4gZX0KdmFyIGJveD1lbCgiZGl2IiwiZ2xhc3MiKTtib3guaWQ9InRyIjsKdmFyIHRoPWVsKCJkaXYiLCJ0aCIpLHR0bD1lbCgiYiIsbnVsbCwiVHJlbmRpbmcgXHUyNWJlIiksdGFicz1lbCgic3BhbiIsInRhYnMiKSx0bT1lbCgic3BhbiIsInRtIiwiIik7CnRoLmFwcGVuZENoaWxkKHR0bCk7dGguYXBwZW5kQ2hpbGQodGFicyk7dmFyIGJiPWVsKCJpIiwiYmIiLCJcdTI1YjYgQnJpZWZpbmciKTt0aC5hcHBlbmRDaGlsZChiYik7dGguYXBwZW5kQ2hpbGQodG0pOwp2YXIgdGs9ZWwoImRpdiIsInRrIiksdGtpbj1lbCgiZGl2IiwidGtpbiIpO3RrLmFwcGVuZENoaWxkKHRraW4pOwp2YXIgdGw9ZWwoImRpdiIsInRsIik7dGwuYXBwZW5kQ2hpbGQoZWwoImRpdiIsbnVsbCwiTG9hZGluZyB0cmVuZGluZy4uLiIpKTsKYm94LmFwcGVuZENoaWxkKHRoKTtib3guYXBwZW5kQ2hpbGQodGspO2JveC5hcHBlbmRDaGlsZCh0bCk7CnZhciB3az1kb2N1bWVudC5nZXRFbGVtZW50QnlJZCgid29yayIpOwppZih3ayYmd2sucGFyZW50Tm9kZSl7d2sucGFyZW50Tm9kZS5pbnNlcnRCZWZvcmUoYm94LHdrKX1lbHNle2JveC5zdHlsZS5jc3NUZXh0PSJwb3NpdGlvbjpmaXhlZDtib3R0b206MTRweDtyaWdodDoxNHB4O3dpZHRoOjQyMHB4O3otaW5kZXg6NDAiO2RvY3VtZW50LmJvZHkuYXBwZW5kQ2hpbGQoYm94KX0KdmFyIEQ9bnVsbCxjdXI9IlRlY2giLGJ1c3k9ZmFsc2UsTkFNRVM9WyJUZWNoIiwiQnVzaW5lc3MiLCJNYXJrZXRzIiwiV29ybGQiLCJTY2llbmNlIiwiU3BvcnRzIl07CmZ1bmN0aW9uIGZtdChwKXtyZXR1cm4gTnVtYmVyKHApLnRvTG9jYWxlU3RyaW5nKHVuZGVmaW5lZCx7bWF4aW11bUZyYWN0aW9uRGlnaXRzOjJ9KX0KZnVuY3Rpb24gYXJyb3coYyl7cmV0dXJuIChjPj0wPyJcdTI1YjIiOiJcdTI1YmMiKStNYXRoLmFicyhjKS50b0ZpeGVkKDIpKyIlIn0KZnVuY3Rpb24gcGFpbnRUYWJzKCl7dGFicy5pbm5lckhUTUw9IiI7TkFNRVMuZm9yRWFjaChmdW5jdGlvbihuKXt2YXIgaT1lbCgiaSIsbj09Y3VyPyJvbiI6IiIsbik7aS5vbmNsaWNrPWZ1bmN0aW9uKGUpe2Uuc3RvcFByb3BhZ2F0aW9uKCk7Y3VyPW47cGFpbnRUYWJzKCk7cGFpbnRMaXN0KCl9O3RhYnMuYXBwZW5kQ2hpbGQoaSl9KX0KZnVuY3Rpb24gcGFpbnRUaWNrZXIoKXt0a2luLmlubmVySFRNTD0iIjtpZighRHx8IUQub2t8fCEoRC5tYXJrZXRzfHxbXSkubGVuZ3RoKXt0ay5zdHlsZS5kaXNwbGF5PSJub25lIjtyZXR1cm59dGsuc3R5bGUuZGlzcGxheT0iIjsKIGZvcih2YXIgcj0wO3I8MjtyKyspRC5tYXJrZXRzLmZvckVhY2goZnVuY3Rpb24obSl7dGtpbi5hcHBlbmRDaGlsZChlbCgic3BhbiIsbS5jPj0wPyJ1cCI6ImRuIixtLm4rIiAiK2ZtdChtLnApKyIgIithcnJvdyhtLmMpKSl9KX0KZnVuY3Rpb24gcGFpbnRMaXN0KCl7dGwuaW5uZXJIVE1MPSIiOwogaWYoIUR8fCFELm9rKXt0bC5hcHBlbmRDaGlsZChlbCgiZGl2IixudWxsLCJUcmVuZGluZyBpcyBvZmZsaW5lIHJpZ2h0IG5vdy4iKSk7cmV0dXJufQogaWYoY3VyPT0iTWFya2V0cyIpeyhELm1hcmtldHN8fFtdKS5mb3JFYWNoKGZ1bmN0aW9uKG0pe3ZhciBhPWVsKCJhIik7YS5hcHBlbmRDaGlsZChlbCgic3BhbiIsbnVsbCxtLm4pKTthLmFwcGVuZENoaWxkKGVsKCJzbWFsbCIsbS5jPj0wPyJ1cCI6ImRuIixmbXQobS5wKSsiICAiK2Fycm93KG0uYykpKTt0bC5hcHBlbmRDaGlsZChhKX0pO3JldHVybn0KIHZhciBMPShELnRhYnMmJkQudGFic1tjdXJdKXx8W107CiBpZighTC5sZW5ndGgpdGwuYXBwZW5kQ2hpbGQoZWwoImRpdiIsbnVsbCwiTm90aGluZyBsb2FkZWQgZm9yICIrY3VyKyIuIikpOwogTC5mb3JFYWNoKGZ1bmN0aW9uKHgpe3ZhciBhPWVsKCJhIik7YS5kYXRhc2V0LnU9eC51O2EuYXBwZW5kQ2hpbGQoZWwoInNwYW4iLG51bGwseC50KSk7YS5hcHBlbmRDaGlsZChlbCgic21hbGwiLG51bGwseC5zKSk7dGwuYXBwZW5kQ2hpbGQoYSl9KX0KZnVuY3Rpb24gcGFpbnQoZCl7RD1kO2lmKGQmJmQub3JkZXImJmQub3JkZXIubGVuZ3RoKXtOQU1FUz1kLm9yZGVyO2lmKE5BTUVTLmluZGV4T2YoY3VyKTwwKWN1cj1OQU1FU1swXX1wYWludFRhYnMoKTtwYWludFRpY2tlcigpO3BhaW50TGlzdCgpOwogdG0udGV4dENvbnRlbnQ9KGQmJmQub2spPygidXBkYXRlZCAiK25ldyBEYXRlKGQudHMqMTAwMCkudG9Mb2NhbGVUaW1lU3RyaW5nKFtdLHtob3VyOiIyLWRpZ2l0IixtaW51dGU6IjItZGlnaXQifSkrKGQuc3RhbGU/IiAob2ZmbGluZSkiOiIiKSk6IiJ9CmZ1bmN0aW9uIGxvYWQoZil7aWYoYnVzeSlyZXR1cm47dHJ5e2lmKHdpbmRvdy5weXdlYnZpZXcmJnB5d2Vidmlldy5hcGkmJnB5d2Vidmlldy5hcGkuZ2V0X3RyZW5kaW5nKXtidXN5PXRydWU7CiBweXdlYnZpZXcuYXBpLmdldF90cmVuZGluZyghIWYpLnRoZW4oZnVuY3Rpb24oZCl7YnVzeT1mYWxzZTtwYWludChkKX0sZnVuY3Rpb24oKXtidXN5PWZhbHNlfSl9fWNhdGNoKGUpe2J1c3k9ZmFsc2V9fQp0dGwub25jbGljaz1mdW5jdGlvbigpe2JveC5jbGFzc0xpc3QudG9nZ2xlKCJtaW4iKX07CnRtLnRpdGxlPSJDbGljayB0byByZWZyZXNoIjsKdG0ub25jbGljaz1mdW5jdGlvbihlKXtlLnN0b3BQcm9wYWdhdGlvbigpO3RtLnRleHRDb250ZW50PSJyZWZyZXNoaW5nLi4uIjtsb2FkKHRydWUpfTsKdGwub25jbGljaz1mdW5jdGlvbihlKXt2YXIgYT1lLnRhcmdldC5jbG9zZXN0KCJhIik7aWYoYSYmYS5kYXRhc2V0LnUmJndpbmRvdy5weXdlYnZpZXcpcHl3ZWJ2aWV3LmFwaS5vcGVuX2xpbmsoYS5kYXRhc2V0LnUpfTsKcGFpbnRUYWJzKCk7CnZhciBvbj1mYWxzZTsKYmIub25jbGljaz1mdW5jdGlvbihlKXtlLnN0b3BQcm9wYWdhdGlvbigpO2lmKCF3aW5kb3cucHl3ZWJ2aWV3KXJldHVybjsKIGlmKG9uKXtweXdlYnZpZXcuYXBpLmJyaWVmX3N0b3AoKTtvbj1mYWxzZTtiYi50ZXh0Q29udGVudD0iXHUyNWI2IEJyaWVmaW5nIjtyZXR1cm59CiBiYi50ZXh0Q29udGVudD0ibG9hZGluZy4uLiI7CiBweXdlYnZpZXcuYXBpLmJyaWVmX3N0YXJ0KCkudGhlbihmdW5jdGlvbihyKXsKICBpZihyJiZyLm9rKXtvbj10cnVlO2JiLnRleHRDb250ZW50PSJcdTI1YTAgU3RvcCI7CiAgIChmdW5jdGlvbiBjaGsoKXtzZXRUaW1lb3V0KGZ1bmN0aW9uKCl7cHl3ZWJ2aWV3LmFwaS5icmllZl9ydW5uaW5nKCkudGhlbihmdW5jdGlvbih4KXtpZih4KXtjaGsoKX1lbHNle29uPWZhbHNlO2JiLnRleHRDb250ZW50PSJcdTI1YjYgQnJpZWZpbmcifX0pfSwxNTAwKX0pKCl9CiAgZWxzZXtiYi50ZXh0Q29udGVudD0ociYmci5tc2cpfHwiQnJpZWZpbmcgZmFpbGVkIjtzZXRUaW1lb3V0KGZ1bmN0aW9uKCl7YmIudGV4dENvbnRlbnQ9Ilx1MjViNiBCcmllZmluZyJ9LDMwMDApfX0pfTsKd2luZG93LmFkZEV2ZW50TGlzdGVuZXIoInB5d2Vidmlld3JlYWR5IixmdW5jdGlvbigpe2xvYWQoKX0pOwpzZXRUaW1lb3V0KGxvYWQsMjAwMCk7c2V0VGltZW91dChsb2FkLDcwMDApO3NldEludGVydmFsKGxvYWQsMTIwMDAwMCk7Cn0pKCk7"))()</script>'''


if __name__ == "__main__":
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("mellisa.assistant")
    except Exception:
        pass
    import base64 as _b64, os as _os
    try:
        _bgd = _b64.b64encode(open(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "assets", "bg.png"), "rb").read()).decode()
    except Exception as _e:
        _bgd = ""
        print("bg not loaded:", _e)
    _bgstyle = r'''<style>
#bgart{display:block!important;opacity:.14!important}
html{background:#060304!important}body{background:transparent!important;text-shadow:0 1px 2px rgba(0,0,0,.85)}
body::after{content:"";position:fixed;inset:0;z-index:-1;pointer-events:none;opacity:.8;background:url(data:image/png;base64,@@BG@@) center/auto 100% no-repeat}
body::before{content:"";position:fixed;top:0;left:0;right:0;height:8px;z-index:31;pointer-events:none;background:conic-gradient(from 150deg at 50% 0,#b3121c 0 60deg,transparent 0) 0 0/12px 8px;filter:drop-shadow(0 0 4px #e11)}
html::after{content:"";position:fixed;bottom:0;left:0;right:0;height:8px;z-index:31;pointer-events:none;background:conic-gradient(from 330deg at 50% 100%,#b3121c 0 60deg,transparent 0) 0 0/12px 8px;filter:drop-shadow(0 0 4px #e11)}
button,select,input,textarea{border:1px solid #b3121c!important;box-shadow:0 0 8px rgba(225,20,20,.3)}
button:hover{box-shadow:0 0 14px rgba(255,40,40,.7)}
::-webkit-scrollbar{width:8px;height:8px}
::-webkit-scrollbar-thumb{background:#8b0f14;border-radius:4px}
::selection{background:#b3121c;color:#fff}
/*clearglass*/
:root{--fg:#f6f1f1!important;--panel:rgba(12,4,6,.55)!important}
.glass{background:linear-gradient(135deg,rgba(255,255,255,.08),rgba(255,255,255,.02))!important;x-off:blur(2px) saturate(150%)!important;-webkit-x-off:blur(2px) saturate(150%)!important;border:1px solid rgba(255,255,255,.3)!important}
body{text-shadow:0 1px 3px #000,0 0 8px rgba(0,0,0,.85)}
#con{background:rgba(0,0,0,.3);border-radius:14px;padding:10px 12px}
button,select,#in input,.hh input{background:rgba(0,0,0,.28)!important}
select option{background:#140608!important;color:#f6f1f1!important}
input[type=email],input[placeholder*="mail" i]{color:#000!important;-webkit-text-fill-color:#000!important;background:#fff!important;caret-color:#000!important}input[type=password],input[placeholder*="pass" i]{color:#000!important;-webkit-text-fill-color:#000!important;background:#fff!important;caret-color:#000!important}</style>'''
    HTML = HTML + _bgstyle.replace("@@BG@@", _bgd)
    from features import applock
    if not applock.unlock():
        raise SystemExit('Locked.')
    api = Api(discover())
    webview.create_window(load_config()["ai_name"], html=HTML + ONLINE_SNIPPET, js_api=api,
                          width=1180, height=720, min_size=(900, 560))
    webview.start()
    import os
    os._exit(0)





