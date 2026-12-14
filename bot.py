"""
Bondus Telegram bot.
- Replies to /start with a button that opens the Mini App.
- Sets the blue "menu button" (next to the chat box) to open the Mini App.

Run:  python bot.py   (keep it running next to app.py)
"""
import os
import time

import requests


def load_env(path=os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")):
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


load_env()
BOT_TOKEN = os.environ["BOT_TOKEN"]
WEBAPP_URL = os.environ["WEBAPP_URL"]          # must be https://
API = f"https://api.telegram.org/bot{BOT_TOKEN}"

WELCOME = (
    "🦉 សួស្តី {name}! សូមស្វាគមន៍មកកាន់ Bondus Math.\n\n"
    "រៀនគណិតវិទ្យាថ្នាក់ទី 10–12 តាមផែនការផ្ទាល់ខ្លួនរបស់អ្នក។\n"
    "ចុចប៊ូតុងខាងក្រោម ដើម្បីចាប់ផ្តើម 👇\n\n"
    "Hi {name}! Welcome to Bondus Math – your personal maths learning companion."
)


def call(method, **params):
    r = requests.post(f"{API}/{method}", json=params, timeout=60)
    return r.json()


def setup():
    call("setMyCommands", commands=[
        {"command": "start", "description": "Open Bondus Math"},
        {"command": "help", "description": "How to use Bondus"},
    ])
    call("setChatMenuButton", menu_button={
        "type": "web_app",
        "text": "Bondus",
        "web_app": {"url": WEBAPP_URL},
    })


def open_button():
    return {"inline_keyboard": [[
        {"text": "📚 បើក Bondus / Open Bondus", "web_app": {"url": WEBAPP_URL}}
    ]]}


def handle(update):
    msg = update.get("message")
    if not msg or "text" not in msg:
        return
    chat_id = msg["chat"]["id"]
    name = msg["from"].get("first_name", "")
    text = msg["text"].strip()

    if text.startswith("/start"):
        call("sendMessage", chat_id=chat_id, text=WELCOME.format(name=name),
             reply_markup=open_button())
    elif text.startswith("/help"):
        call("sendMessage", chat_id=chat_id,
             text="1. Open Bondus\n2. Choose your grade\n3. Do the short test\n"
                  "4. Follow your roadmap, one topic at a time\n5. Ask the AI tutor when stuck 🦉",
             reply_markup=open_button())
    else:
        call("sendMessage", chat_id=chat_id,
             text="Tap the button to study in Bondus 👇", reply_markup=open_button())


def main():
    setup()
    print("Bondus bot is running. Press Ctrl+C to stop.")
    offset = None
    while True:
        try:
            res = call("getUpdates", offset=offset, timeout=50)
            for update in res.get("result", []):
                offset = update["update_id"] + 1
                handle(update)
        except requests.RequestException as e:
            print("Network error, retrying:", e)
            time.sleep(3)


if __name__ == "__main__":
    main()
