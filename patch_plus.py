p = 'gui.py'
s = open(p, newline='').read().replace('\r\n', '\n')
def rep(a, b):
    global s
    assert s.count(a) == 1, a[:40]
    s = s.replace(a, b)
rep('<div id="in"><input id="inp"', '<div id="in"><button id="plus" title="Upload file" onclick="pywebview.api.upload()">+</button><input id="inp"')
rep('</style>\n<div id="splash">', '#plus{width:46px;flex:none;padding:0;text-align:center;font-size:1.6em;line-height:1;border-radius:50%}\n</style>\n<div id="splash">')
s = s.replace(' <button onclick="pywebview.api.upload()">Upload file</button>\n', '')
open(p, 'w', newline='').write(s.replace('\n', '\r\n'))
