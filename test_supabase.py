"""Проверка подключения к Supabase: создать тестового пользователя, прочитать, удалить."""
import json
import os
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
env = dict(
    line.strip().split("=", 1)
    for line in open(os.path.join(HERE, ".env"), encoding="utf-8")
    if "=" in line and not line.startswith("#")
)
URL = env["SUPABASE_URL"].rstrip("/") + "/rest/v1"
KEY = env["SUPABASE_SECRET_KEY"]
TEST_ID = 999999999


def call(method, path, body=None):
    req = urllib.request.Request(
        URL + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "apikey": KEY,
            "Authorization": f"Bearer {KEY}",
            "Content-Type": "application/json",
            "Prefer": "return=representation",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            text = r.read().decode()
            return r.status, json.loads(text) if text else None
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


status, data = call("POST", "/users", {"telegram_id": TEST_ID, "username": "test_user"})
print("Добавление:", status, data)
status, data = call("GET", f"/users?telegram_id=eq.{TEST_ID}")
print("Чтение:    ", status, data)
status, data = call("DELETE", f"/users?telegram_id=eq.{TEST_ID}")
print("Удаление:  ", status, data)
status, data = call("GET", f"/users?telegram_id=eq.{TEST_ID}")
print("После удаления:", status, data)
