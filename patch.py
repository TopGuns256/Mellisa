p = "gui_glass.py"
s = open(p, encoding="utf-8-sig").read()
old = """        shown = [m for m in self._mods if key(m) in pinned]
        hidden = [m for m in self._mods if m not in shown]
"""
new = """        sub = ("customize", "effect", "icon", "look", "voice")
        mine = lambda m: any(x in key(m) for x in sub) and key(m) != "settings"
        shown = [m for m in self._mods if (key(m) in pinned or key(m) == "settings") and not mine(m)]
        hidden = [m for m in self._mods if m not in shown and not mine(m)]
"""
assert old in s, "pattern not found"
open(p, "w", encoding="utf-8").write(s.replace(old, new))
print("patched")
