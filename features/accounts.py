import json, hashlib, hmac, os, re
from pathlib import Path

FILE = Path(__file__).resolve().parent.parent / "data" / "accounts.json"
current_user = None

def _load():
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}

def _hash(pw, salt):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200000).hex()

def signup(email, pw):
    email = email.strip().lower()
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        return "Enter a valid email address."
    if len(pw) < 8:
        return "Password must be at least 8 characters."
    users = _load()
    if email in users:
        return "That email already has an account. Log in instead."
    salt = os.urandom(16).hex()
    users[email] = {"salt": salt, "hash": _hash(pw, salt)}
    FILE.parent.mkdir(exist_ok=True)
    FILE.write_text(json.dumps(users), encoding="utf-8")
    return "Account created."

def login(email, pw):
    global current_user
    email = email.strip().lower()
    u = _load().get(email)
    if not u or not hmac.compare_digest(u["hash"], _hash(pw, u["salt"])):
        return "Wrong email or password."
    current_user = email
    return "Logged in."

def logout():
    global current_user
    current_user = None
    return "Logged out."
