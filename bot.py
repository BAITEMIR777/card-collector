"""Telegram-бот Card Collector: регистрация, меню, рейтинг и задания в чате."""

import html
import json
import os
import random
import re
import secrets
import threading
import time
import urllib.parse
from collections import Counter
from pathlib import Path

import requests
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent
load_dotenv(ROOT / ".env")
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
PACK_PRICE = 10       # монет за пак (то же число зашито в buy_pack в базе)
QUIZ_LIMIT = 50       # вопросов в день (то же число зашито в quiz_next в базе)
esc = html.escape


# ---------- Telegram ----------

def tg(method: str, **params):
    resp = requests.post(f"{TG_API}/{method}", json=params, timeout=60)
    data = resp.json()
    if not data.get("ok"):
        desc = data.get("description", "")
        if "message is not modified" not in desc:
            print(f"Ошибка {method}: {desc}")
    return data.get("result")


def send(chat_id: int, text: str, markup=None):
    tg("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML",
       **({"reply_markup": markup} if markup else {}))


def edit(chat_id: int, message_id: int, text: str, markup=None):
    tg("editMessageText", chat_id=chat_id, message_id=message_id, text=text, parse_mode="HTML",
       reply_markup=markup or {"inline_keyboard": []})


def answer_cb(cb_id: str, text: str = "", alert: bool = False):
    tg("answerCallbackQuery", callback_query_id=cb_id, text=text, show_alert=alert)


# ---------- Supabase ----------

def db_get(table: str, **params) -> list:
    r = requests.get(f"{DB}/{table}", headers=DB_HEADERS, params=params, timeout=20)
    r.raise_for_status()
    return r.json()


def rpc(name: str, **params) -> dict:
    r = requests.post(f"{DB}/rpc/{name}", headers=DB_HEADERS, json=params, timeout=20)
    if r.status_code >= 400:
        raise RuntimeError(f"{name}: {r.text}")
    return r.json()


def get_user(telegram_id: int):
    rows = db_get("users", telegram_id=f"eq.{telegram_id}")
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


# ---------- Тексты и меню ----------

def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def packs_word(n: int, free: bool = False) -> str:
    if free:
        return f"{n} {plural(n, 'бесплатный пак', 'бесплатных пака', 'бесплатных паков')}"
    return f"{n} {plural(n, 'пак', 'пака', 'паков')}"


def menu_markup(user: dict) -> dict:
    query = urllib.parse.urlencode({
        "username": user["username"],
        "packs": user["packs_left"],
        "cards": count_cards(user["telegram_id"]),
    })
    rows = [
        [{"text": "⚽ Открыть Card Collector", "web_app": {"url": f"{WEBAPP_URL}?{query}"}}],
        [{"text": "🏆 Рейтинг игроков", "callback_data": "rating"}],
        [{"text": "🎯 Задания", "callback_data": "quiz"}],
    ]
    if user["coins"] >= PACK_PRICE:
        rows.append([{"text": f"🛒 Купить пак ({PACK_PRICE} 🪙)", "callback_data": "buy"}])
    return {"inline_keyboard": rows}


def menu_text(user: dict) -> str:
    text = (f"С возвращением в <b>Card Collector</b> ⚽\n\n"
            f"Привет, <b>{esc(user['username'])}</b>! "
            f"У тебя <b>{packs_word(user['packs_left'])}</b> и <b>{user['coins']} 🪙</b>\n")
    if user["packs_left"] == 0 and user["coins"] < PACK_PRICE:
        return text + f"Паки закончились — зарабатывай 🪙 в заданиях: {PACK_PRICE} 🪙 = 1 пак."
    return text + "Открывай и собирай легенд футбола:"


def registered_text(user: dict) -> str:
    return (f"Отлично, <b>{esc(user['username'])}</b>!\n\n"
            f"Тебе подарено <b>{packs_word(user['packs_left'], free=True)}</b> 🎁\n"
            "Открывай и собирай легенд футбола:")


BACK = {"inline_keyboard": [[{"text": "⬅️ Назад", "callback_data": "menu"}]]}
MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


def rating_text(telegram_id: int) -> str:
    cols = "telegram_id,username,points,place"
    top = db_get("leaderboard", select=cols, order="place.asc,cards.desc,username.asc", limit=10)
    if not top:
        return "🏆 <b>Рейтинг игроков</b>\n\nПока никого нет."

    def line(r):
        s = f"{MEDALS.get(r['place'], str(r['place']) + '.')} {esc(r['username'])} — {r['points']} " \
            f"{plural(r['points'], 'очко', 'очка', 'очков')}"
        return f"<b>{s}</b>" if r["telegram_id"] == telegram_id else s

    lines = [line(r) for r in top]
    if not any(r["telegram_id"] == telegram_id for r in top):
        me = db_get("leaderboard", select=cols, telegram_id=f"eq.{telegram_id}")
        if me:
            lines += ["…", line(me[0])]
    return ("🏆 <b>Рейтинг игроков</b>\n<i>Очки — сумма рейтингов всех карточек</i>\n\n" + "\n".join(lines))


# ---------- Задания: вопросы из cards.json ----------

CARDS = json.loads((ROOT / "cards.json").read_text(encoding="utf-8"))
OUTFIELD = [c for c in CARDS if "PAC" in c["stats"]]
KEEPERS = [c for c in CARDS if "DIV" in c["stats"]]
NAME_COUNT = Counter(c["name"] for c in CARDS)
NATION_RU = {
    "Argentina": "Аргентина", "Belgium": "Бельгия", "Brazil": "Бразилия", "Bulgaria": "Болгария",
    "Cameroon": "Камерун", "Canada": "Канада", "Colombia": "Колумбия", "Czech Republic": "Чехия",
    "Egypt": "Египет", "England": "Англия", "France": "Франция", "Germany": "Германия", "Ghana": "Гана",
    "Hungary": "Венгрия", "Italy": "Италия", "Ivory Coast": "Кот-д’Ивуар", "Jamaica": "Ямайка",
    "Japan": "Япония", "Korea Republic": "Южная Корея", "Malawi": "Малави", "Mexico": "Мексика",
    "Netherlands": "Нидерланды", "Northern Ireland": "Северная Ирландия", "Norway": "Норвегия",
    "Poland": "Польша", "Portugal": "Португалия", "Scotland": "Шотландия", "Spain": "Испания",
    "Sweden": "Швеция", "Türkiye": "Турция", "Ukraine": "Украина", "United States": "США",
}
NATIONS = sorted(set(c["nation"] for c in CARDS))


def label(c: dict) -> str:
    """Имя карточки; если у игрока несколько версий — с версией, чтобы вопрос был однозначным."""
    return f"{c['name']} ({c['version']})" if NAME_COUNT[c["name"]] > 1 else c["name"]


def q_compare():
    stat, verb = random.choice([("PAC", "быстрее"), ("SHO", "сильнее в ударе")])
    while True:
        a, b = random.sample(OUTFIELD, 2)
        if a["name"] != b["name"] and a["stats"][stat] != b["stats"][stat]:
            break
    win = a if a["stats"][stat] > b["stats"][stat] else b
    lose = b if win is a else a
    return {
        "text": f"Кто {verb}: <b>{esc(label(a))}</b> или <b>{esc(label(b))}</b>?",
        "options": [label(a), label(b)],
        "correct": 0 if win is a else 1,
        "answer": f"{label(win)} ({stat} {win['stats'][stat]} против {lose['stats'][stat]})",
        "row": True,
    }


def q_nation():
    c = random.choice(CARDS)
    wrong = random.sample([n for n in NATIONS if n != c["nation"]], 2)
    options = [c["nation"]] + wrong
    random.shuffle(options)
    return {
        "text": f"Из какой страны <b>{esc(c['name'])}</b>?",
        "options": [NATION_RU.get(n, n) for n in options],
        "correct": options.index(c["nation"]),
        "answer": NATION_RU.get(c["nation"], c["nation"]),
        "row": False,
    }


def q_rating():
    truth = random.random() < 0.5            # поровну правды и лжи
    c = random.choice([c for c in CARDS if (c["rating"] > 90) == truth])
    return {
        "text": f"Правда или ложь: у <b>{esc(label(c))}</b> рейтинг выше 90?",
        "options": ["✅ Правда", "❌ Ложь"],
        "correct": 0 if truth else 1,
        "answer": f"{'правда' if truth else 'ложь'}, рейтинг {c['rating']}",
        "row": True,
    }


def q_stats():
    pool = random.choice([OUTFIELD] * 9 + [KEEPERS])
    c = random.choice(pool)
    others = list({x["name"]: x for x in pool if x["name"] != c["name"]}.values())
    options = [c["name"]] + [x["name"] for x in random.sample(others, 2)]
    random.shuffle(options)
    items = [f"{k} {v}" for k, v in c["stats"].items()]
    stats = " · ".join(items[:3]) + "\n" + " · ".join(items[3:])
    return {
        "text": f"Угадай игрока по статам:\n\n<code>{stats}</code>\nПозиция: {c['position']}",
        "options": options,
        "correct": options.index(c["name"]),
        "answer": c["name"],
        "row": False,
    }


def make_question() -> dict:
    return random.choice([q_compare, q_nation, q_rating, q_stats])()


# Сообщение с заданием, которое сейчас «живое» в каждом чате. Нажал «Стоп» — запись удаляется,
# и отложенная смена вопроса уже не сработает.
active: dict[int, int] = {}
active_lock = threading.Lock()


def ask_question(chat_id: int, message_id: int, telegram_id: int):
    q = make_question()
    qid = secrets.token_hex(4)
    res = rpc("quiz_next", p_telegram_id=telegram_id,
              p_question={"id": qid, "correct": q["correct"], "answer": q["answer"]})
    if not res["ok"]:
        with active_lock:
            active.pop(chat_id, None)
        edit(chat_id, message_id,
             f"🎯 На сегодня всё: ты ответил на {QUIZ_LIMIT} вопросов.\n"
             f"Возвращайся завтра! У тебя <b>{res['coins']} 🪙</b>", BACK)
        return

    buttons = [{"text": opt, "callback_data": f"qa:{qid}:{i}"} for i, opt in enumerate(q["options"])]
    side_by_side = q["row"] and all(len(o) <= 20 for o in q["options"])   # длинные — друг под другом
    rows = [buttons] if side_by_side else [[b] for b in buttons]
    rows.append([{"text": "⏹ Стоп", "callback_data": "stop"}])
    with active_lock:
        active[chat_id] = message_id
    edit(chat_id, message_id,
         f"🎯 <b>Вопрос {res['count']}/{QUIZ_LIMIT}</b> · {res['coins']} 🪙\n\n{q['text']}",
         {"inline_keyboard": rows})


def next_question_later(chat_id: int, message_id: int, telegram_id: int, delay: float):
    def run():
        with active_lock:
            if active.get(chat_id) != message_id:
                return                       # пока ждали, нажали «Стоп»
        try:
            ask_question(chat_id, message_id, telegram_id)
        except Exception as e:               # noqa: BLE001 — поток не должен падать молча
            print(f"Ошибка задания: {e}")
    threading.Timer(delay, run).start()


def handle_answer(cb: dict, chat_id: int, message_id: int, telegram_id: int, data: str):
    _, qid, choice = data.split(":")
    res = rpc("quiz_answer", p_telegram_id=telegram_id, p_qid=qid, p_choice=int(choice))
    if res.get("stale"):
        answer_cb(cb["id"], "Этот вопрос уже неактуален")
        return
    answer_cb(cb["id"])
    with active_lock:
        active[chat_id] = message_id
    if res["correct"]:
        edit(chat_id, message_id, f"✅ Верно! +1 🪙\n\nУ тебя <b>{res['coins']} 🪙</b>")
        next_question_later(chat_id, message_id, telegram_id, 1.0)
    else:
        edit(chat_id, message_id, f"❌ Неверно, правильно: <b>{esc(res['answer'])}</b>")
        next_question_later(chat_id, message_id, telegram_id, 1.5)


# ---------- Обработка апдейтов ----------

def handle_message(msg: dict):
    chat_id = msg["chat"]["id"]
    telegram_id = msg["from"]["id"]
    text = (msg.get("text") or "").strip()

    user = get_user(telegram_id)
    if user:
        send(chat_id, menu_text(user), menu_markup(user))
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
    send(chat_id, registered_text(user), menu_markup(user))


def handle_callback(cb: dict):
    msg = cb.get("message")
    if not msg or msg["chat"]["type"] != "private":
        return answer_cb(cb["id"])
    chat_id, message_id = msg["chat"]["id"], msg["message_id"]
    telegram_id = cb["from"]["id"]
    data = cb.get("data") or ""

    if data.startswith("qa:"):
        return handle_answer(cb, chat_id, message_id, telegram_id, data)

    user = get_user(telegram_id)
    if not user:
        return answer_cb(cb["id"], "Сначала зарегистрируйся: /start", alert=True)

    if data == "rating":
        answer_cb(cb["id"])
        edit(chat_id, message_id, rating_text(telegram_id), BACK)
    elif data == "quiz":
        answer_cb(cb["id"])
        ask_question(chat_id, message_id, telegram_id)
    elif data in ("menu", "stop"):
        with active_lock:
            active.pop(chat_id, None)
        answer_cb(cb["id"])
        edit(chat_id, message_id, menu_text(user), menu_markup(user))
    elif data == "buy":
        res = rpc("buy_pack", p_telegram_id=telegram_id)
        if not res["ok"]:
            return answer_cb(cb["id"], f"Нужно {PACK_PRICE} 🪙 — отвечай на задания", alert=True)
        answer_cb(cb["id"], f"🛒 Пак куплен! Паков: {res['packs_left']}")
        user = {**user, "packs_left": res["packs_left"], "coins": res["coins"]}
        edit(chat_id, message_id, menu_text(user), menu_markup(user))
    else:
        answer_cb(cb["id"])


def main():
    print(f"Бот запущен. Mini App: {WEBAPP_URL}\nCtrl+C — остановить.")
    offset = None
    while True:
        try:
            updates = tg("getUpdates", offset=offset, timeout=50,
                         allowed_updates=["message", "callback_query"]) or []
        except requests.RequestException as e:
            print(f"Сетевая ошибка: {e}")
            time.sleep(3)
            continue

        for upd in updates:
            offset = upd["update_id"] + 1
            msg, cb = upd.get("message"), upd.get("callback_query")
            try:
                if cb:
                    handle_callback(cb)
                elif msg and msg["chat"]["type"] == "private":
                    handle_message(msg)
            except (requests.RequestException, RuntimeError) as e:
                print(f"Ошибка базы: {e}")
                chat = (cb or {}).get("message", msg or {}).get("chat", {}).get("id")
                if cb:
                    answer_cb(cb["id"], "Не получилось связаться с базой, попробуй ещё раз", alert=True)
                elif chat:
                    send(chat, "Не получилось связаться с базой, попробуй ещё раз через минуту.")


if __name__ == "__main__":
    main()
