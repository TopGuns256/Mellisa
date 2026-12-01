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
