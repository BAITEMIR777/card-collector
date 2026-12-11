"""Проверка бота: подключён ли webhook и были ли ошибки.

Запуск: .venv/bin/python tools/check_bot.py
Чтобы заново подключить webhook (например, после смены WEBHOOK_SECRET): добавь --reset
"""

import os
import sys
from datetime import datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
API = f"https://api.telegram.org/bot{os.environ['BOT_TOKEN']}"
URL = f"{os.environ['SUPABASE_URL'].rstrip('/')}/functions/v1/telegram_bot"

if "--reset" in sys.argv:
    r = requests.post(f"{API}/setWebhook", json={
        "url": URL, "secret_token": os.environ["WEBHOOK_SECRET"],
        "allowed_updates": ["message", "callback_query"],
    }, timeout=30).json()
    print("setWebhook:", r.get("description"))

info = requests.get(f"{API}/getWebhookInfo", timeout=30).json()["result"]
print("Webhook:        ", info.get("url") or "НЕ ПОДКЛЮЧЁН")
print("Ждут обработки: ", info.get("pending_update_count"))
if info.get("last_error_date"):
    when = datetime.fromtimestamp(info["last_error_date"]).strftime("%d.%m %H:%M")
    print(f"Последняя ошибка: {when} — {info.get('last_error_message')}")
else:
    print("Ошибок нет")
