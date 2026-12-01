from datetime import datetime
from pathlib import Path

NAME = "Mellisa AI Assistant"
NOTES = Path("notes.txt")
TODOS = Path("todos.txt")


def read_lines(f):
    return f.read_text().splitlines() if f.exists() else []


def write_lines(f, lines):
    f.write_text("\n".join(lines) + ("\n" if lines else ""))


def show_time():
    print(datetime.now().strftime("%A, %d %B %Y, %H:%M"))


def calculator():
    try:
        a = float(input("First number: "))
        op = input("Operator (+ - * /): ").strip()
        b = float(input("Second number: "))
        results = {"+": a + b, "-": a - b, "*": a * b,
                   "/": a / b if b else "cannot divide by 0"}
        print("=", results.get(op, "unknown operator"))
    except ValueError:
        print("That's not a number.")


def notes():
    note = input("New note (blank to view all): ").strip()
    if note:
        with NOTES.open("a") as f:
            f.write(note + "\n")
        print("Saved.")
    else:
        for i, n in enumerate(read_lines(NOTES), 1):
            print(f"{i}. {n}")


def todos():
    items = read_lines(TODOS)
    for i, t in enumerate(items, 1):
        print(f"{i}. {t}")
    cmd = input("add <task> / done <number> / enter to go back: ").strip()
    if cmd.startswith("add "):
        items.append(cmd[4:])
        write_lines(TODOS, items)
    elif cmd.startswith("done ") and cmd[5:].isdigit() and 1 <= int(cmd[5:]) <= len(items):
        items.pop(int(cmd[5:]) - 1)
        write_lines(TODOS, items)


MENU = {
    "1": ("Time and date", show_time),
    "2": ("Calculator", calculator),
    "3": ("Notes", notes),
    "4": ("To-do list", todos),
}

print("=" * 30)
print(f"  {NAME}")
print("=" * 30)
user = input(f"Hello! I'm {NAME}. What's your name? ").strip() or "friend"
print(f"Nice to meet you, {user}!")

while True:
    print("\nMenu:")
    for key, (label, _) in MENU.items():
        print(f"  {key}. {label}")
    print("  0. Exit")
    choice = input("> ").strip()
    if choice == "0":
        print(f"{NAME}: Goodbye, {user}!")
        break
    if choice in MENU:
        MENU[choice][1]()
    else:
        print("Unknown option.")