import json
import shutil
import sys
from pathlib import Path

import core

arg = " ".join(sys.argv[1:]).strip().strip('"').strip("'")
home = Path.home()
cands = [Path(arg), home / "Desktop" / arg, home / "OneDrive" / "Desktop" / arg,
         home / "Downloads" / arg]
src = next((c for c in cands if arg and c.is_file()), None)
if not src:
    pngs = [f for d in (home / "Desktop", home / "OneDrive" / "Desktop")
            if d.exists() for f in d.glob("*.png")]
    print("Not found. PNGs on your Desktop:", [f.name for f in pngs] or "none")
    raise SystemExit
dest = core.DATA / src.name
shutil.copy(src, dest)
cfg = core.load_config()
cfg["icon"] = src.name
for n in ("save_config", "write_config", "set_config"):
    f = getattr(core, n, None)
    if f:
        f(cfg)
        break
else:
    p = getattr(core, "CONFIG_FILE", None) or getattr(core, "CONFIG", None)
    with open(p, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2)
print("Icon set:", dest)
