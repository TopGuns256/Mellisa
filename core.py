import json
from pathlib import Path

DATA = Path(__file__).parent / "data"
DATA.mkdir(exist_ok=True)


def read_lines(name):
    f = DATA / name
    return f.read_text(encoding="utf-8").splitlines() if f.exists() else []


def write_lines(name, lines):
    (DATA / name).write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def load_profile():
    f = DATA / "profile.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


def save_profile(profile):
    (DATA / "profile.json").write_text(json.dumps(profile, indent=2), encoding="utf-8")

DEFAULTS = {
    "ai_name": "Mellisa",
    "theme": "dark",
    "font": "Consolas",
    "font_size": 11,
    "accent": "#4f8cff",
}

THEMES = {
    "dark": {"bg": "#1e1e2e", "fg": "#e6e6e6", "panel": "#2a2a3c"},
    "light": {"bg": "#f3f3f3", "fg": "#1a1a1a", "panel": "#ffffff"},
    "hacker": {"bg": "#000000", "fg": "#00ff66", "panel": "#0a1a0f"},
    "ocean": {"bg": "#0b2a3c", "fg": "#d8f1ff", "panel": "#12405a"},
    "rose": {"bg": "#2b1620", "fg": "#ffe3ee", "panel": "#44202f"},
}


def load_config():
    cfg = dict(DEFAULTS)
    f = DATA / "config.json"
    if f.exists():
        try:
            cfg.update(json.loads(f.read_text(encoding="utf-8")))
        except Exception:
            pass
    return cfg


def save_config(cfg):
    (DATA / "config.json").write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def ai_name():
    return load_config()["ai_name"]
