p = "gui_glass.py"
s = open(p, encoding="utf-8-sig").read()
if "_run_inline" in s:
    raise SystemExit("already patched")

old_in = s[s.index("    def _gui_input(self, prompt=\"\"):"):s.index("    def submit(self, text):")]
new_in = """    def _gui_input(self, prompt=""):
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
        print(f"\\n=== {mod.LABEL} ===")
        try:
            mod.run(self._profile)
        except KeyboardInterrupt:
            print("\\n(stopped)")
        except Exception as e:
            print(f"\\n(error: {e})")
        finally:
            self._depth -= 1
        print("\\n(back to chat)")

"""
s = s.replace(old_in, new_in, 1)
s = s.replace("        self._thread = None\n", "        self._thread = None\n        self._depth = 0\n        self._cur = \"\"\n", 1)
s = s.replace("        sys.stdout = Writer(self._out_q)\n        builtins.input = self._gui_input\n",
              "        sys.stdout = Writer(self._out_q)\n        self._cur = key(mod)\n        self._depth = 0\n        builtins.input = self._gui_input\n", 1)
open(p, "w", encoding="utf-8").write(s)
print("patched")
