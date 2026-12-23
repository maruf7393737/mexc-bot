"""HTTP server (stdlib only) serving the Mini App + JSON API.

The Mini App is the primary system: every screen (Home, Connect, Spot,
Futures, Wallet, Market, Settings) is backed by an /api/* endpoint here.

Telegram Mini App auth: validates initData HMAC with the bot token when a
token is configured. Local dev without token: set ALLOW_DEV_USER=true and
DEV_TELEGRAM_ID. Never log request bodies (they may contain API keys).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mexc_client import MexcError
from p2p import search_ads as p2p_search_ads
from service import Service
from store import StoreError

STATIC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static", "index.html")


def validate_init_data(init_data: str, bot_token: str) -> int | None:
    if not init_data or not bot_token:
        return None
    pairs = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    received = pairs.pop("hash", None)
    if not received:
        return None
    check = "\n".join(f"{k}={pairs[k]}" for k in sorted(pairs))
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, received):
        return None
    # Reject replayed initData: a captured launch string must not stay
    # valid forever. 24h keeps a Mini App session usable while bounding
    # the replay window; reopening the app issues fresh initData.
    try:
        auth_date = int(pairs.get("auth_date", "0"))
    except ValueError:
        return None
    now = int(time.time())
    if auth_date <= 0 or auth_date > now + 300 or now - auth_date > 86400:
        return None
    try:
        return int(json.loads(pairs.get("user", "{}"))["id"])
    except Exception:
        return None


def make_handler(service: Service, bot_token: str | None = None):
    if bot_token is None:
        bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    signup_url = os.environ.get("MEXC_SIGNUP_URL", "https://www.mexc.com/register")
    login_url = os.environ.get("MEXC_LOGIN_URL", "https://www.mexc.com/login")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # keep secrets out of logs
            pass

        def _send(self, status, body, ctype="application/json"):
            raw = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def _user_id(self):
            uid = validate_init_data(self.headers.get("X-Telegram-Init-Data", ""), bot_token)
            if uid:
                return uid
            # Dev bypass only when no bot token is configured (local test).
            # With a token (production) it must never grant access, even if
            # ALLOW_DEV_USER was left set in the environment.
            if not bot_token and os.environ.get("ALLOW_DEV_USER", "").lower() == "true":
                return int(os.environ.get("DEV_TELEGRAM_ID", "1"))
            return None

        def _body(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length > 65536:
                raise MexcError("Request খুব বড়।")
            return json.loads(self.rfile.read(length) or b"{}")

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            try:
                if parsed.path in ("/", "/app"):
                    with open(STATIC, "rb") as f:
                        return self._send(200, f.read(), "text/html; charset=utf-8")
                if parsed.path == "/health":
                    return self._send(200, {"ok": True})
                uid = self._user_id()
                if not uid:
                    return self._send(401, {"error": "Telegram Mini App থেকে খোলো।"})
                query = urllib.parse.parse_qs(parsed.query)
                if parsed.path == "/api/status":
                    data = service.status(uid)
                    data.update(signup_url=signup_url, login_url=login_url)
                    return self._send(200, data)
                if parsed.path == "/api/home":
                    data = service.home_summary(uid)
                    data.update(signup_url=signup_url, login_url=login_url)
                    return self._send(200, data)
                if parsed.path == "/api/market-list":
                    return self._send(200, service.market_list(
                        query.get("q", [""])[0],
                        int(query.get("limit", ["50"])[0] or 50)))
                if parsed.path == "/api/market":
                    symbol = query.get("symbol", ["BTCUSDT"])[0]
                    return self._send(200, service.market(symbol))
                if parsed.path == "/api/coin-networks":
                    return self._send(200, service.coin_networks(
                        uid, query.get("coin", ["USDT"])[0]))
                if parsed.path == "/api/chart":
                    return self._send(200, service.chart(
                        query.get("symbol", ["BTC_USDT"])[0],
                        query.get("interval", ["15m"])[0]))
                if parsed.path == "/api/spot":
                    return self._send(200, service.spot_view(
                        uid, query.get("symbol", ["BTCUSDT"])[0]))
                if parsed.path == "/api/futures":
                    return self._send(200, service.futures_view(
                        uid, query.get("symbol", ["BTC_USDT"])[0]))
                return self._send(404, {"error": "পাওয়া যায়নি।"})
            except (MexcError, StoreError) as e:
                return self._send(400, {"error": getattr(e, "bn", str(e))})
            except Exception:
                return self._send(500, {"error": "সার্ভারে সমস্যা হয়েছে।"})

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            try:
                uid = self._user_id()
                if not uid:
                    return self._send(401, {"error": "Telegram Mini App থেকে খোলো।"})
                body = self._body()
                if parsed.path == "/api/connect":
                    return self._send(200, service.connect(
                        uid, body.get("access_key", ""), body.get("secret_key", "")))
                if parsed.path == "/api/disconnect":
                    return self._send(200, service.disconnect(uid))
                if parsed.path == "/api/preview":
                    return self._send(200, service.preview(uid, body.get("kind", ""),
                                                           body.get("params") or {}))
                if parsed.path == "/api/confirm":
                    return self._send(200, service.confirm(uid, body.get("preview_id", "")))
                if parsed.path == "/api/p2p-ads":
                    return self._send(200, p2p_search_ads(
                        asset=body.get("asset", "USDT"),
                        fiat=body.get("fiat", "BDT"),
                        trade_type=body.get("trade_type", "BUY"),
                        pay_types=body.get("pay_types") or [],
                        amount=body.get("amount"),
                        merchant_only=bool(body.get("merchant_only"))))
                if parsed.path == "/api/deposit-address":
                    return self._send(200, {"addresses": service.deposit_address(
                        uid, body.get("coin", "USDT"), body.get("network"))})
                return self._send(404, {"error": "পাওয়া যায়নি।"})
            except (MexcError, StoreError) as e:
                return self._send(400, {"error": getattr(e, "bn", str(e))})
            except Exception:
                return self._send(500, {"error": "সার্ভারে সমস্যা হয়েছে।"})

    return Handler


def serve(service: Service, host: str = "0.0.0.0", port: int = 8080):
    server = ThreadingHTTPServer((host, port), make_handler(service))
    print(f"MEXC Mini App: http://{host}:{port}/app")
    server.serve_forever()
