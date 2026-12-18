"""Telegram bot (long polling, stdlib urllib only). Bengali UI.

Mini App-first: when WEBAPP_URL is set, /start is just a short welcome +
one big "Open Mini App" button; everything (connect, spot, futures, wallet,
market) happens inside the Mini App. The chat menu below is only a fallback
for when WEBAPP_URL is not configured yet.

No email/password login or signup inside the bot, ever. Sign Up / Login
buttons open MEXC's official pages where the user solves captcha/2FA himself;
the bot never sees password, captcha or 2FA. Connection = API key only.
Secret-key messages are deleted right after reading and never logged.
"""
from __future__ import annotations

import json
import os
import urllib.request

from mexc_client import MexcError
from service import Service, fmt
from store import StoreError

SIGNUP_URL = os.environ.get("MEXC_SIGNUP_URL", "https://www.mexc.com/register")
LOGIN_URL = os.environ.get("MEXC_LOGIN_URL", "https://www.mexc.com/login")
WEBAPP_URL = os.environ.get("WEBAPP_URL", "")

HELP = (
    "ℹ️ সাহায্য\n\n"
    "1) MEXC অ্যাকাউন্ট না থাকলে Sign Up বাটনে MEXC-এর অফিসিয়াল পেজে অ্যাকাউন্ট খোলো।\n"
    "2) অ্যাকাউন্ট থাকলে Login বাটনে MEXC-এর নিজের পেজে login করো, captcha/2FA নিজে দাও। "
    "বট কখনো তোমার password/captcha/2FA দেখবে না, চাইবেও না।\n"
    "3) MEXC-তে Profile → API Management → Create API Key।\n"
    "   Permission: Spot/Futures view + Futures Order placing ON, Withdraw OFF রাখো।\n"
    "   Futures API-তে KYC-verified অ্যাকাউন্ট লাগে।\n"
    "4) Connect API দিয়ে Access Key + Secret Key বসাও। Key encrypted সেভ থাকে।\n"
    "5) সব trade-এ আগে Preview, তারপর Confirm। Auto-trading নেই।\n"
    "6) Withdraw default বন্ধ।"
)


class TelegramBot:
    def __init__(self, token: str, service: Service, webapp_url: str | None = None):
        self.token = token
        self.service = service
        self.webapp_url = WEBAPP_URL if webapp_url is None else webapp_url
        self._offset = 0
        self._pending_access: dict[int, str] = {}  # chat_id -> access key awaiting secret

    def api(self, method: str, payload: dict):
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{self.token}/{method}",
            data=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=40) as resp:
            return json.loads(resp.read())

    def send(self, chat_id, text, keyboard=None):
        payload = {"chat_id": chat_id, "text": text}
        if keyboard:
            payload["reply_markup"] = {"inline_keyboard": keyboard}
        return self.api("sendMessage", payload)

    def menu_keyboard(self):
        rows = [[{"text": "📝 Sign Up (MEXC)", "url": SIGNUP_URL},
                 {"text": "🔐 Login (MEXC)", "url": LOGIN_URL}],
                [{"text": "🔌 Connect API", "callback_data": "connect"}],
                [{"text": "💱 Spot", "callback_data": "spot"},
                 {"text": "📈 Futures", "callback_data": "futures"}],
                [{"text": "⬇️ Deposit", "callback_data": "deposit"},
                 {"text": "⬆️ Withdraw", "callback_data": "withdraw"}],
                [{"text": "📊 Market", "callback_data": "market"},
                 {"text": "🧾 Orders/Positions", "callback_data": "orders"}],
                [{"text": "ℹ️ Help", "callback_data": "help"}]]
        if self.webapp_url:
            rows.insert(0, [{"text": "🚀 Mini App খোলো",
                             "web_app": {"url": self.webapp_url}}])
        return rows

    def start_keyboard(self):
        """Mini App-first: one big button. Fallback menu only without WEBAPP_URL."""
        if self.webapp_url:
            return [[{"text": "🚀 MEXC Mini App খোলো",
                      "web_app": {"url": self.webapp_url}}]]
        return self.menu_keyboard()

    def setup_menu_button(self):
        """Point the chat menu button at the Mini App (BotFather alternative)."""
        if not self.webapp_url:
            return False
        try:
            self.api("setChatMenuButton", {"menu_button": {
                "type": "web_app", "text": "MEXC App",
                "web_app": {"url": self.webapp_url}}})
            return True
        except Exception:
            return False

    def start_text(self, user_id: int) -> str:
        connected = self.service.store.connected(user_id)
        if self.webapp_url:
            return ("🟣 MEXC Mini App-এ স্বাগতম!\n\n"
                    + ("✅ তোমার MEXC অ্যাকাউন্ট connect আছে।" if connected
                       else "নিচের বাটনে Mini App খুলে MEXC অ্যাকাউন্ট connect করো।")
                    + "\nSpot, Futures, Deposit, Withdraw, Market — সব অ্যাপের ভিতরে।")
        return ("🟣 MEXC Bot-এ স্বাগতম!\n\n"
                + ("✅ তোমার MEXC API Key connect আছে।" if connected
                   else "আগে Sign Up/Login করে MEXC থেকে API Key বানিয়ে Connect করো।")
                + "\nসব trade-এ Preview + Confirm লাগবে।")

    def handle_message(self, msg: dict):
        chat_id = msg["chat"]["id"]
        user_id = msg.get("from", {}).get("id", chat_id)
        text = (msg.get("text") or "").strip()
        if chat_id in self._pending_access and text and not text.startswith("/"):
            access = self._pending_access.pop(chat_id)
            try:  # delete the secret from chat immediately
                self.api("deleteMessage", {"chat_id": chat_id, "message_id": msg["message_id"]})
            except Exception:
                pass
            try:
                result = self.service.connect(user_id, access, text)
                self.send(chat_id, "✅ Connect হয়ে গেছে! Balance আছে এমন asset: "
                          f"{result['assets_with_balance']}টা।", self.menu_keyboard())
            except (MexcError, StoreError) as e:
                self.send(chat_id, "⚠️ " + getattr(e, "bn", str(e)), self.menu_keyboard())
            return
        if text.startswith("/start") or text.startswith("/menu"):
            self.send(chat_id, self.start_text(user_id), self.start_keyboard())
        elif text.startswith("/help"):
            self.send(chat_id, HELP, self.menu_keyboard())
        elif text.startswith("/disconnect"):
            self.service.store.delete(user_id)
            self.send(chat_id, "API Key মুছে দেওয়া হয়েছে। MEXC থেকেও key delete করে দিও।",
                      self.menu_keyboard())
        else:
            self.send(chat_id, self.start_text(user_id), self.start_keyboard())

    def handle_callback(self, cb: dict):
        chat_id = cb["message"]["chat"]["id"]
        user_id = cb.get("from", {}).get("id", chat_id)
        data = cb.get("data", "")
        try:
            self.api("answerCallbackQuery", {"callback_query_id": cb["id"]})
        except Exception:
            pass
        try:
            if data == "connect":
                self._pending_access[chat_id] = ""  # marker: next text = access key
                self.send(chat_id, "Access Key পাঠাও। এরপর Secret Key চাইবো, "
                          "সেটা পাঠালেই মেসেজটা মুছে দেবো।\n"
                          "⚠️ MEXC password কখনো পাঠিও না, বট চায়ও না।")
                # two-step: reuse pending dict with empty marker handled below
                self._awaiting_access = getattr(self, "_awaiting_access", set())
                self._awaiting_access.add(chat_id)
                self._pending_access.pop(chat_id, None)
            elif data == "help":
                self.send(chat_id, HELP, self.menu_keyboard())
            elif data in ("spot", "futures", "deposit", "withdraw"):
                label = {"spot": "Spot", "futures": "Futures",
                         "deposit": "Deposit", "withdraw": "Withdraw"}[data]
                extra = ("\nWithdraw default বন্ধ আছে।" if data == "withdraw" else "")
                self.send(chat_id, f"{label} Mini App থেকে সবচেয়ে সহজে হবে।{extra}",
                          self.menu_keyboard())
            elif data == "market":
                m = self.service.market("BTCUSDT")
                self.send(chat_id, f"📊 BTC এখন {fmt(m.get('spot_price'))} USDT",
                          self.menu_keyboard())
            elif data == "orders":
                home = self.service.home(user_id)
                if not home.get("connected"):
                    self.send(chat_id, "আগে API Key connect করো।", self.menu_keyboard())
                else:
                    lines = ["🧾 Positions:"]
                    for p in home.get("positions") or []:
                        lines.append(f"{p.get('symbol')} "
                                     f"{'LONG' if p.get('positionType') == 1 else 'SHORT'} "
                                     f"vol {fmt(p.get('holdVol'))} entry {fmt(p.get('holdAvgPrice'))}")
                    if len(lines) == 1:
                        lines.append("খোলা position নেই।")
                    self.send(chat_id, "\n".join(lines), self.menu_keyboard())
        except (MexcError, StoreError) as e:
            self.send(chat_id, "⚠️ " + getattr(e, "bn", str(e)), self.menu_keyboard())

    def handle_update(self, update: dict):
        if "message" in update:
            msg = update["message"]
            chat_id = msg["chat"]["id"]
            text = (msg.get("text") or "").strip()
            awaiting = getattr(self, "_awaiting_access", set())
            if chat_id in awaiting and text and not text.startswith("/"):
                awaiting.discard(chat_id)
                self._pending_access[chat_id] = text
                try:
                    self.api("deleteMessage", {"chat_id": chat_id,
                                               "message_id": msg["message_id"]})
                except Exception:
                    pass
                self.send(chat_id, "এবার Secret Key পাঠাও। পাঠালেই মেসেজ মুছে দেবো।")
                return
            self.handle_message(msg)
        elif "callback_query" in update:
            self.handle_callback(update["callback_query"])

    def run_forever(self):
        self.setup_menu_button()
        print("MEXC Telegram bot polling শুরু…")
        while True:
            try:
                resp = self.api("getUpdates", {"offset": self._offset, "timeout": 30})
                for update in resp.get("result", []):
                    self._offset = update["update_id"] + 1
                    try:
                        self.handle_update(update)
                    except Exception:
                        pass  # never log update bodies (may contain keys)
            except Exception:
                import time
                time.sleep(5)
