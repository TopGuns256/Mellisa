p = "gui_glass.py"
s = open(p, encoding="utf-8-sig").read()
if "def get_history" in s:
    raise SystemExit("already patched")

def rep(old, new):
    global s
    assert old in s, "anchor not found: " + old[:40]
    s = s.replace(old, new, 1)

rep("import builtins\n", "import builtins\nimport json\nimport re\n")
rep("        self._thread = None\n",
    "        self._thread = None\n        self._sess = None\n        self._hlock = threading.Lock()\n")

rep("                items.append(list(self._out_q.get_nowait()))\n", """                it = list(self._out_q.get_nowait())
                if it[0] == "text":
                    self._rec("ai", it[1])
                elif it[0] == "ask":
                    self._save_sess()
                elif it[0] == "done":
                    self._save_sess()
                    self._sess = None
                items.append(it)
""")

rep('        self._out_q.put(("start",))\n',
    '        self._out_q.put(("start",))\n        if k == "chat":\n            self._new_sess()\n')

rep("    def submit(self, text):\n        self._in_q.put(text)\n", """    def submit(self, text):
        if self._sess is not None:
            self._rec("you", text)
            self._save_sess()
        self._in_q.put(text)
""")

methods = """    # ---------- history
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

"""
rep("    def get_charts(self):", methods + "    def get_charts(self):")

rep('<button onclick="pywebview.api.edit_dashboard()">Edit dashboard</button>',
    '<button onclick="showHist()">History</button>\n <button onclick="pywebview.api.edit_dashboard()">Edit dashboard</button>')
rep('<div id="work" class="glass">', '<div id="work" class="glass" style="position:relative">')
rep('  <pre id="con"></pre>', """  <div id="hist" class="glass" style="display:none">
   <div class="hh"><b>History</b><input id="hq" placeholder="Search chats..." oninput="loadHist()"><button onclick="hideHist()">Close</button></div>
   <div class="hb"><div id="hl"></div><div id="hv"><div class="nodata">Pick a chat</div></div></div>
  </div>
  <pre id="con"></pre>""")
rep("</style>", """#hist{position:absolute;inset:0;z-index:5;padding:14px;display:flex;flex-direction:column;gap:10px;
 background:linear-gradient(135deg,color-mix(in srgb,var(--bg) 70%,transparent),color-mix(in srgb,var(--bg) 40%,transparent))!important}
.hh{display:flex;gap:10px;align-items:center}.hh input{flex:1;font:inherit;color:inherit;padding:9px 14px;border-radius:14px;outline:none;
 border:1px solid color-mix(in srgb,var(--fg) 28%,transparent);background:color-mix(in srgb,var(--fg) 8%,transparent)}
.hb{flex:1;display:flex;gap:12px;min-height:0}
#hl{width:34%;overflow-y:auto;display:flex;flex-direction:column;gap:6px}
#hl button{text-align:left}#hl small{opacity:.7}
#hv{flex:1;overflow-y:auto;white-space:pre-wrap;word-wrap:break-word;line-height:1.5}
</style>""")
rep("window.addEventListener('pywebviewready'", """async function loadHist(){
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
function showHist(){$('hist').style.display='flex';loadHist()}
function hideHist(){$('hist').style.display='none'}
window.addEventListener('pywebviewready'""")
open(p, "w", encoding="utf-8").write(s)
print("patched")
