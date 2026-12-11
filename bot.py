"""Telegram-бот Card Collector: регистрация по юзернейму и кнопка мини-приложения."""

import html
import os
import re
import time
import urllib.parse

import requests
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("BOT_TOKEN")
SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
SUPABASE_KEY = os.getenv("SUPABASE_SECRET_KEY")
WEBAPP_URL = os.getenv("WEBAPP_URL", "https://baitemir777.github.io/card-collector/")
if not (TOKEN and SUPABASE_URL and SUPABASE_KEY):
    raise SystemExit("В .env должны быть BOT_TOKEN, SUPABASE_URL и SUPABASE_SECRET_KEY. Образец: .env.example")

TG_API = f"https://api.telegram.org/bot{TOKEN}"
DB = f"{SUPABASE_URL}/rest/v1"
DB_HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
    "Prefer": "return=representation",
}
USERNAME_RE = re.compile(r"^[\w .\-]{2,20}$")  # \w включает русские буквы и цифры


# ---------- Telegram ----------

def tg(method: str, **params):
    resp = requests.post(f"{TG_API}/{method}", json=params, timeout=60)
    data = resp.json()
    if not data.get("ok"):
        print(f"Ошибка {method}: {data.get('description')}")
    return data.get("result")


def send(chat_id: int, text: str, **extra):
    tg("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", **extra)


# ---------- Supabase ----------

def get_user(telegram_id: int):
    r = requests.get(f"{DB}/users", headers=DB_HEADERS,
                     params={"telegram_id": f"eq.{telegram_id}"}, timeout=20)
    r.raise_for_status()
    rows = r.json()
    return rows[0] if rows else None


def create_user(telegram_id: int, username: str):
    r = requests.post(f"{DB}/users", headers=DB_HEADERS,
                      json={"telegram_id": telegram_id, "username": username, "packs_left": 3}, timeout=20)
    r.raise_for_status()
    return r.json()[0]


def count_cards(telegram_id: int) -> int:
    r = requests.head(f"{DB}/user_cards", headers={**DB_HEADERS, "Prefer": "count=exact"},
                      params={"telegram_id": f"eq.{telegram_id}"}, timeout=20)
    r.raise_for_status()
    return int(r.headers.get("Content-Range", "*/0").split("/")[-1] or 0)


# ---------- Сообщения ----------

def packs_phrase(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} бесплатный пак"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return f"{n} бесплатных пака"
    return f"{n} бесплатных паков"


def app_button(user: dict) -> dict:
    query = urllib.parse.urlencode({
        "username": user["username"],
        "packs": user["packs_left"],
        "cards": count_cards(user["telegram_id"]),
    })
    return {"inline_keyboard": [[
        {"text": "⚽ Открыть Card Collector", "web_app": {"url": f"{WEBAPP_URL}?{query}"}}
    ]]}


def send_registered(chat_id: int, user: dict):
    """Сразу после ввода ника."""
    send(
        chat_id,
        f"Отлично, <b>{html.escape(user['username'])}</b>!\n\n"
        f"Тебе подарено <b>{packs_phrase(user['packs_left'])}</b> 🎁\n"
        "Открывай и собирай легенд футбола:",
        reply_markup=app_button(user),
    )


def send_welcome_back(chat_id: int, user: dict):
    """Пользователь уже зарегистрирован."""
    n = user["packs_left"]
    packs = f"У тебя <b>{packs_phrase(n)}</b> 🎁" if n > 0 else "Бесплатные паки закончились"
    send(
        chat_id,
        f"С возвращением в <b>Card Collector</b> ⚽\n\n"
        f"Привет, <b>{html.escape(user['username'])}</b>! {packs}\n"
        "Открывай и собирай легенд футбола:",
        reply_markup=app_button(user),
    )


def handle_message(msg: dict):
    chat_id = msg["chat"]["id"]
    telegram_id = msg["from"]["id"]
    text = (msg.get("text") or "").strip()

    user = get_user(telegram_id)
    if user:
        send_welcome_back(chat_id, user)
        return

    # Пользователя нет: /start или любое сообщение не похожее на юзернейм — просим ввести.
    if not text or text.startswith("/"):
        send(chat_id, "Добро пожаловать в <b>Card Collector</b> ⚽\n\nКак тебя называть в игре? Напиши свой ник.")
        return
    if not USERNAME_RE.match(text):
        send(chat_id, "Ник — от 2 до 20 символов: буквы, цифры, пробел, точка, _ или -. Попробуй ещё раз.")
        return

    user = create_user(telegram_id, text)
    print(f"Новый пользователь: {telegram_id} → {text}")
    send_registered(chat_id, user)


def main():
    print(f"Бот запущен. Mini App: {WEBAPP_URL}\nCtrl+C — остановить.")
    offset = None
    while True:
        try:
            updates = tg("getUpdates", offset=offset, timeout=50, allowed_updates=["message"]) or []
        except requests.RequestException as e:
            print(f"Сетевая ошибка: {e}")
            time.sleep(3)
            continue

        for upd in updates:
            offset = upd["update_id"] + 1
            msg = upd.get("message")
            if not msg or msg["chat"]["type"] != "private":
                continue
            try:
                handle_message(msg)
            except requests.RequestException as e:
                print(f"Ошибка базы: {e}")
                send(msg["chat"]["id"], "Не получилось связаться с базой, попробуй ещё раз через минуту.")


if __name__ == "__main__":
    main()
