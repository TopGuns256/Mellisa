p = "gui_glass.py"
s = open(p, encoding="utf-8-sig").read()
if "def greet" not in s:
    s = s.replace("    def get_charts(self):", """    def greet(self):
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
        return f"{g}{', ' + str(name) if name else ''}! {ai} here. How can I help you?\\n"

    def get_charts(self):""", 1)
old = "write(S.name+': Pick a feature on the left. It opens here.\\n');"
assert old in s, "line not found"
s = s.replace(old, "write(await pywebview.api.greet());pywebview.api.start('chat');", 1)
open(p, "w", encoding="utf-8").write(s)
print("patched")
