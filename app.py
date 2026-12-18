"""Entry point: Mini App web server + Telegram bot polling (if token set).

Run:  python3 app.py
Env:  see .env.example (TELEGRAM_BOT_TOKEN is added later by the owner).
"""
from __future__ import annotations

import os
import threading


def load_env(path: str = ".env") -> None:
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def main():
    load_env(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
    from service import Service
    from store import KeyStore
    from webapp import serve

    db_path = os.environ.get("DB_PATH", os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "data", "mexc_bot.db"))
    service = Service(KeyStore(db_path))
    if not service.store.encryption_ready:
        print("⚠️ ENCRYPTION_KEY সেট নেই — API Key connect বন্ধ থাকবে (README দেখো)।")

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if token:
        from bot import TelegramBot
        threading.Thread(target=TelegramBot(token, service).run_forever,
                         daemon=True).start()
    else:
        print("TELEGRAM_BOT_TOKEN নেই — শুধু Mini App চলছে। "
              "নতুন বটের token .env-এ বসালেই বট চালু হবে।")
    serve(service, port=int(os.environ.get("PORT", "8080")))


if __name__ == "__main__":
    main()
