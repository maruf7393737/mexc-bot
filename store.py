"""Encrypted-at-rest storage for MEXC API keys (SQLite + Fernet).

- ENCRYPTION_KEY env must be a Fernet key. Without it, connecting an account
  is refused (fail closed) instead of storing plaintext.
- Access/Secret are stored only as Fernet ciphertext, never logged/echoed.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time


class StoreError(Exception):
    pass


class KeyStore:
    def __init__(self, db_path: str, encryption_key: str | None = None):
        self.db_path = db_path
        self._lock = threading.Lock()
        key = encryption_key if encryption_key is not None else os.environ.get("ENCRYPTION_KEY", "")
        self._fernet = None
        if key:
            try:
                from cryptography.fernet import Fernet
                self._fernet = Fernet(key.encode())
            except Exception:
                raise StoreError("ENCRYPTION_KEY ঠিক নেই। README দেখে নতুন Fernet key বানাও।")
        if db_path != ":memory:":
            os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS accounts ("
            " telegram_id INTEGER PRIMARY KEY, access_enc BLOB NOT NULL,"
            " secret_enc BLOB NOT NULL, connected_at INTEGER NOT NULL)")
        self._db.commit()

    @property
    def encryption_ready(self) -> bool:
        return self._fernet is not None

    def save(self, telegram_id: int, access_key: str, secret_key: str) -> None:
        if not self._fernet:
            raise StoreError("সার্ভারে ENCRYPTION_KEY সেট নেই, তাই API Key সেভ করা যাবে না।")
        access_key, secret_key = access_key.strip(), secret_key.strip()
        if len(access_key) < 8 or len(secret_key) < 8:
            raise StoreError("API Key ঠিকমতো বসেনি। Access Key আর Secret Key আবার চেক করো।")
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO accounts VALUES (?,?,?,?)",
                (int(telegram_id), self._fernet.encrypt(access_key.encode()),
                 self._fernet.encrypt(secret_key.encode()), int(time.time())))
            self._db.commit()

    def load(self, telegram_id: int) -> tuple[str, str] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT access_enc, secret_enc FROM accounts WHERE telegram_id=?",
                (int(telegram_id),)).fetchone()
        if not row:
            return None
        if not self._fernet:
            raise StoreError("ENCRYPTION_KEY সেট নেই, সেভ করা Key পড়া যাচ্ছে না।")
        return (self._fernet.decrypt(row[0]).decode(),
                self._fernet.decrypt(row[1]).decode())

    def connected(self, telegram_id: int) -> bool:
        with self._lock:
            return self._db.execute(
                "SELECT 1 FROM accounts WHERE telegram_id=?",
                (int(telegram_id),)).fetchone() is not None

    def delete(self, telegram_id: int) -> None:
        with self._lock:
            self._db.execute("DELETE FROM accounts WHERE telegram_id=?", (int(telegram_id),))
            self._db.commit()
