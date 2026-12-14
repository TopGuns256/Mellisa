import re
p = 'gui.py'
s = open(p, newline='').read().replace('\r\n', '\n')
def rep(a, b):
    global s
    assert s.count(a) == 1, a[:40]
    s = s.replace(a, b)

anchor = '    # ---------- optional accounts'
s = re.sub(r"    def upload\(self.*?(?=" + anchor + ")", "", s, flags=re.S)
rep(anchor, r"""    def upload(self, kind="file"):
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

""" + anchor)

rep('onclick="pywebview.api.upload()">+</button>', 'onclick="plusMenu()">+</button>')
rep('  <pre id="con"></pre>\n', '  <pre id="con"></pre>\n  <div id="pmenu" class="glass"><button onclick="pick(\'photo\')">Photo</button><button onclick="pick(\'file\')">Device file</button></div>\n')
rep('</style>\n<div id="splash">', '#pmenu{display:none;position:absolute;left:16px;bottom:74px;z-index:7;padding:8px;flex-direction:column;gap:6px;background:rgba(234,247,252,.93)!important}\n</style>\n<div id="splash">')
rep('function showHist(){', r"""function plusMenu(){const m=$('pmenu');m.style.display=m.style.display==='flex'?'none':'flex'}
function pick(k){$('pmenu').style.display='none';try{pywebview.api.upload(k)}catch(e){write('\n(upload error: '+e+')\n')}}
function showHist(){""")
open(p, 'w', newline='').write(s.replace('\n', '\r\n'))
