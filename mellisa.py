from core import ai_name
from core import load_profile, save_profile
from features import (briefing, launcher, chat, clock, calculator, notes, todos,
                      reminders, converter, expenses, habits, flashcards,
                      sysinfo, password, timer, settings, voice, listen, texttools, finder, wake, customize, customize_voice, customize_icon)

NAME = ai_name()
FEATURES = [briefing, launcher, chat, clock, calculator, notes, todos,
            reminders, converter, expenses, habits, flashcards,
            sysinfo, password, timer, settings, voice, listen, texttools, finder, wake, customize, customize_voice, customize_icon]
GREETINGS = {
    "friendly": "Hey {user}! Good to see you.",
    "formal": "Good day, {user}. How may I assist you?",
    "playful": "Yo {user}! Ready to cause some trouble?",
}

profile = load_profile()
print("=" * 30)
print(f"  {NAME}")
print("=" * 30)
if not profile.get("name"):
    profile["name"] = input(f"Hello! I'm {NAME}. What's your name? ").strip() or "friend"
    save_profile(profile)
greeting = GREETINGS[profile.get("style", "friendly")].format(user=profile["name"])
print(greeting)
voice.speak(greeting, profile)

while True:
    reminders.check_due()
    print("\nMenu:")
    for i, f in enumerate(FEATURES, 1):
        print(f"  {i}. {f.LABEL}")
    print("  0. Exit")
    choice = input("> ").strip()
    if choice == "0":
        print(f"{NAME}: Goodbye, {profile['name']}!")
        voice.speak(f"Goodbye, {profile['name']}!", profile)
        break
    if choice.isdigit() and 1 <= int(choice) <= len(FEATURES):
        FEATURES[int(choice) - 1].run(profile)
    else:
        print("Unknown option.")










