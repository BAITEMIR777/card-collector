"""Загрузить cards.json в таблицу cards в Supabase (повторный запуск обновляет записи)."""
import json
import os

import requests
from dotenv import load_dotenv

load_dotenv()
URL = os.environ["SUPABASE_URL"].rstrip("/") + "/rest/v1/cards"
KEY = os.environ["SUPABASE_SECRET_KEY"]
HEADERS = {
    "apikey": KEY,
    "Authorization": f"Bearer {KEY}",
    "Content-Type": "application/json",
    "Prefer": "resolution=merge-duplicates,return=minimal",
}
FIELDS = ("id", "name", "rating", "version", "category", "position", "club", "nation", "stats", "image")

here = os.path.dirname(os.path.abspath(__file__))
cards = json.load(open(os.path.join(here, "cards.json"), encoding="utf-8"))
rows = [{k: c[k] for k in FIELDS} for c in cards]

r = requests.post(URL, headers=HEADERS, json=rows, timeout=60)
if not r.ok:
    raise SystemExit(f"Ошибка {r.status_code}: {r.text}")

r = requests.head(URL, headers={**HEADERS, "Prefer": "count=exact"}, timeout=20)
print(f"Загружено {len(rows)} карточек, в таблице сейчас: {r.headers.get('Content-Range', '?').split('/')[-1]}")
