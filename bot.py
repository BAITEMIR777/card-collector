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
PACK_PRICE = 10       # звёзд за пак (то же число зашито в buy_pack в базе)
QUIZ_LIMIT = 50       # вопросов в день (то же число зашито в quiz_next в базе)
TOTAL_CARDS = len(json.loads((ROOT / "cards.json").read_text(encoding="utf-8")))
QUESTIONS = json.loads((ROOT / "questions.json").read_text(encoding="utf-8"))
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
    """Отправляет сообщение и возвращает его message_id."""
    res = tg("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML",
             **({"reply_markup": markup} if markup else {}))
    return (res or {}).get("message_id")


def edit(chat_id: int, message_id: int, text: str, markup=None):
    tg("editMessageText", chat_id=chat_id, message_id=message_id, text=text, parse_mode="HTML",
       reply_markup=markup or {"inline_keyboard": []})


def delete(chat_id: int, message_id: int):
    tg("deleteMessage", chat_id=chat_id, message_id=message_id)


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


def card_stats(telegram_id: int) -> dict:
    """uniq — разных карточек, cards — всего карточек с дубликатами."""
    rows = db_get("leaderboard", select="uniq,cards", telegram_id=f"eq.{telegram_id}")
    return rows[0] if rows else {"uniq": 0, "cards": 0}


# ---------- Меню ----------

def plural(n: int, one: str, few: str, many: str) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def menu(user: dict) -> tuple[str, dict]:
    """Текст и кнопки приветствия."""
    stats = card_stats(user["telegram_id"])
    if user["packs_left"] > 0:
        text = (f"⚽ <b>Card Collector</b>\n\n"
                f"🎁 Паки: <b>{user['packs_left']}</b>\n"
                f"⭐ Звёзды: <b>{user['coins']}</b>\n"
                f"📚 Коллекция: <b>{stats['uniq']}/{TOTAL_CARDS}</b>")
    else:
        text = ("🎁 Паки закончились\n\n"
                "Решай задания и получай ⭐\n"
                f"{PACK_PRICE} ⭐ = 1 пак\n"
                f"У тебя: <b>{user['coins']}/{PACK_PRICE}</b> ⭐")

    query = urllib.parse.urlencode({"username": user["username"], "packs": user["packs_left"],
                                    "cards": stats["cards"]})
    rows = [
        [{"text": "⚽ Открыть Card Collector", "web_app": {"url": f"{WEBAPP_URL}?{query}"}}],
        [{"text": "🏆 Рейтинг игроков", "callback_data": "rating"}],
        [{"text": "🎯 Задания", "callback_data": "quiz"}],
    ]
    if user["coins"] >= PACK_PRICE:
        rows.append([{"text": f"🛒 Купить пак ({PACK_PRICE} ⭐)", "callback_data": "buy"}])
    return text, {"inline_keyboard": rows}


def registered_text(user: dict) -> str:
    n = user["packs_left"]
    return (f"Отлично, <b>{esc(user['username'])}</b>!\n\n"
            f"Тебе подарено <b>{n} {plural(n, 'бесплатный пак', 'бесплатных пака', 'бесплатных паков')}</b> 🎁\n"
            "Открывай и собирай легенд футбола:")


def refresh_menu(chat_id: int, menu_id: int, telegram_id: int):
    user = get_user(telegram_id)
    if user and menu_id:
        edit(chat_id, menu_id, *menu(user))


# ---------- Рейтинг: по числу уникальных карточек ----------

def rating_text(telegram_id: int) -> str:
    cols = "telegram_id,username,uniq,place"
    top = db_get("leaderboard", select=cols, order="place.asc", limit=10)
    if not top:
        return "🏆 <b>Рейтинг игроков</b>\n\nПока никого нет."

    def line(r):
        s = f"{r['place']}. {esc(r['username'])} — {r['uniq']}/{TOTAL_CARDS}"
        return f"<b>{s}</b>" if r["telegram_id"] == telegram_id else s

    lines = [line(r) for r in top]
    if not any(r["telegram_id"] == telegram_id for r in top):
        me = db_get("leaderboard", select=cols, telegram_id=f"eq.{telegram_id}")
        if me:
            lines += ["…", line(me[0])]
    return "🏆 <b>Рейтинг игроков</b>\n<i>Сколько разных карточек собрано</i>\n\n" + "\n".join(lines)


CLOSE = {"inline_keyboard": [[{"text": "✖️ Закрыть", "callback_data": "close"}]]}


# ---------- Задания: вопросы из questions.json ----------
# Задания — отдельное сообщение. В кнопках зашит id сообщения-приветствия (menu_id),
# чтобы после «Стоп» обновить в нём цифры даже после перезапуска бота.

# Сообщение с заданием, которое сейчас «живое» в каждом чате. Нажал «Стоп» — запись удаляется,
# и отложенная смена вопроса уже не сработает.
active: dict[int, int] = {}
active_lock = threading.Lock()


def pick_question(seen: list[int]) -> dict:
    """Случайный ещё не пройденный вопрос; варианты перемешиваются (кроме «Правда/Ложь»)."""
    seen_set = set(seen or [])
    pool = [q for q in QUESTIONS if q["id"] not in seen_set] or QUESTIONS
    q = random.choice(pool)
    options = list(q["options"])
    answer = options[q["correct"]]
    if q["type"] != "tf":
        random.shuffle(options)
    return {"n": q["id"], "text": q["q"], "options": options, "correct": options.index(answer),
            "answer": answer, "row": q["type"] == "tf"}


def ask_question(chat_id: int, telegram_id: int, menu_id: int, quiz_id: int | None = None):
    """Показывает следующий вопрос: новым сообщением (quiz_id=None) или в том же сообщении."""
    user = get_user(telegram_id)
    q = pick_question(user.get("quiz_seen"))
    qid = secrets.token_hex(4)
    res = rpc("quiz_next", p_telegram_id=telegram_id, p_total=len(QUESTIONS),
              p_question={"id": qid, "n": q["n"], "correct": q["correct"], "answer": q["answer"]})
    stop = {"text": "⏹ Стоп", "callback_data": f"stop:{menu_id}"}

    if not res["ok"]:
        text = (f"🎯 На сегодня всё: ты ответил на {QUIZ_LIMIT} вопросов.\n"
                f"Возвращайся завтра! У тебя <b>{res['coins']} ⭐</b>")
        markup = {"inline_keyboard": [[stop]]}
    else:
        buttons = [{"text": opt, "callback_data": f"qa:{qid}:{i}:{menu_id}"} for i, opt in enumerate(q["options"])]
        rows = [buttons] if q["row"] else [[b] for b in buttons]
        rows.append([stop])
        text = f"🎯 <b>Вопрос {res['count']}/{QUIZ_LIMIT}</b> · {res['coins']} ⭐\n\n{q['text']}"
        markup = {"inline_keyboard": rows}

    if quiz_id is None:
        quiz_id = send(chat_id, text, markup)
    else:
        edit(chat_id, quiz_id, text, markup)
    with active_lock:
        if res["ok"] and quiz_id:
            active[chat_id] = quiz_id
        else:
            active.pop(chat_id, None)


def next_question_later(chat_id: int, quiz_id: int, telegram_id: int, menu_id: int, delay: float):
    def run():
        with active_lock:
            if active.get(chat_id) != quiz_id:
                return                       # пока ждали, нажали «Стоп»
        try:
            ask_question(chat_id, telegram_id, menu_id, quiz_id)
        except Exception as e:               # noqa: BLE001 — поток не должен падать молча
            print(f"Ошибка задания: {e}")
    threading.Timer(delay, run).start()


def handle_answer(cb: dict, chat_id: int, quiz_id: int, telegram_id: int, data: str):
    parts = data.split(":")
    qid, choice = parts[1], int(parts[2])
    menu_id = int(parts[3]) if len(parts) > 3 else 0
    res = rpc("quiz_answer", p_telegram_id=telegram_id, p_qid=qid, p_choice=choice)
    if res.get("stale"):
        answer_cb(cb["id"], "Этот вопрос уже неактуален")
        return
    answer_cb(cb["id"])
    with active_lock:
        active[chat_id] = quiz_id
    if res["correct"]:
        edit(chat_id, quiz_id, f"✅ Верно! +1 ⭐\n\nУ тебя <b>{res['coins']} ⭐</b>")
        next_question_later(chat_id, quiz_id, telegram_id, menu_id, 1.0)
    else:
        edit(chat_id, quiz_id, f"❌ Неверно, правильно: <b>{esc(res['answer'])}</b>")
        next_question_later(chat_id, quiz_id, telegram_id, menu_id, 1.5)


# ---------- Обработка апдейтов ----------

def handle_message(msg: dict):
    chat_id = msg["chat"]["id"]
    telegram_id = msg["from"]["id"]
    text = (msg.get("text") or "").strip()

    user = get_user(telegram_id)
    if user:
        send(chat_id, *menu(user))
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
    send(chat_id, registered_text(user), menu(user)[1])


def handle_callback(cb: dict):
    msg = cb.get("message")
    if not msg or msg["chat"]["type"] != "private":
        return answer_cb(cb["id"])
    chat_id, message_id = msg["chat"]["id"], msg["message_id"]
    telegram_id = cb["from"]["id"]
    data = cb.get("data") or ""

    if data.startswith("qa:"):
        return handle_answer(cb, chat_id, message_id, telegram_id, data)
    if data == "close":                                  # закрыть рейтинг
        answer_cb(cb["id"])
        return delete(chat_id, message_id)
    if data.startswith("stop:"):                         # закрыть задания и обновить приветствие
        with active_lock:
            if active.get(chat_id) == message_id:
                active.pop(chat_id)
        answer_cb(cb["id"])
        delete(chat_id, message_id)
        return refresh_menu(chat_id, int(data.split(":")[1]), telegram_id)

    user = get_user(telegram_id)
    if not user:
        return answer_cb(cb["id"], "Сначала зарегистрируйся: /start", alert=True)

    if data == "rating":
        answer_cb(cb["id"])
        send(chat_id, rating_text(telegram_id), CLOSE)
    elif data == "quiz":
        answer_cb(cb["id"])
        ask_question(chat_id, telegram_id, menu_id=message_id)
    elif data == "buy":
        res = rpc("buy_pack", p_telegram_id=telegram_id)
        if not res["ok"]:
            return answer_cb(cb["id"], f"Нужно {PACK_PRICE} ⭐ — решай задания", alert=True)
        answer_cb(cb["id"], f"🛒 Пак куплен! Паков: {res['packs_left']}")
        edit(chat_id, message_id, *menu({**user, "packs_left": res["packs_left"], "coins": res["coins"]}))
    else:                                                # кнопки из старых версий бота
        answer_cb(cb["id"])
        edit(chat_id, message_id, *menu(user))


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
                if cb:
                    answer_cb(cb["id"], "Не получилось связаться с базой, попробуй ещё раз", alert=True)
                elif msg:
                    send(msg["chat"]["id"], "Не получилось связаться с базой, попробуй ещё раз через минуту.")


if __name__ == "__main__":
    main()
