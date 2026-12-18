"""MEXC API client (spot v3 + futures/contract v1).

Verified against official docs (2026-12-18):
- Spot: https://mexcdevelop.github.io/apidocs/spot_v3_en/
  Base https://api.mexc.com, header X-MEXC-APIKEY, SIGNED = HMAC-SHA256
  (secret as key, totalParams = query string + body as value), lowercase hex,
  timestamp in ms, recvWindow default 5000.
- Contract: https://mexcdevelop.github.io/apidocs/contract_v1_en/
  Base https://contract.mexc.com, headers ApiKey / Request-Time / Signature.
  Signature target = accessKey + timestamp + paramString, where paramString is
  dictionary-sorted k=v&... for GET/DELETE and the exact JSON string for POST.
  HMAC-SHA256 with secret key, hex digest (no base64).

Secrets are never logged and never included in error messages.
On HTTP 429 we stop immediately (no retry storm) and surface a Bengali message.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request

SPOT_BASE = "https://api.mexc.com"
CONTRACT_BASE = "https://contract.mexc.com"


class MexcError(Exception):
    """User-safe error. `bn` is the Bengali message shown to the user."""

    def __init__(self, bn: str, code: str | int | None = None, status: int | None = None):
        super().__init__(bn)
        self.bn = bn
        self.code = code
        self.status = status


def spot_sign(secret: str, total_params: str) -> str:
    return hmac.new(secret.encode(), total_params.encode(), hashlib.sha256).hexdigest()


def contract_sign(access_key: str, secret: str, timestamp_ms: int, param_string: str) -> str:
    target = f"{access_key}{timestamp_ms}{param_string}"
    return hmac.new(secret.encode(), target.encode(), hashlib.sha256).hexdigest()


def _bn_for_status(status: int) -> str:
    if status == 429:
        return "MEXC rate limit দিয়েছে। একটু অপেক্ষা করে আবার চেষ্টা করো।"
    if status in (401, 403):
        return "API Key কাজ করছে না। Key, permission আর IP whitelist চেক করো।"
    if status >= 500:
        return "MEXC সার্ভারে সমস্যা। অর্ডার গেছে কিনা নিশ্চিত না হয়ে আবার পাঠিও না, আগে Orders/Positions চেক করো।"
    return "MEXC অনুরোধটা নেয়নি। তথ্য চেক করে আবার চেষ্টা করো।"


class MexcClient:
    """One user's MEXC credentials. `transport` is injectable for offline tests:
    transport(method, url, headers, body_bytes) -> (status, parsed_json_or_text)
    """

    def __init__(self, access_key: str, secret_key: str, transport=None, timeout: float = 15.0,
                 spot_base: str = SPOT_BASE, contract_base: str = CONTRACT_BASE):
        self._access = access_key
        self._secret = secret_key
        self._transport = transport or self._urllib_transport
        self._timeout = timeout
        self.spot_base = spot_base.rstrip("/")
        self.contract_base = contract_base.rstrip("/")

    def __repr__(self):  # never leak keys
        return "MexcClient(access_key=***, secret_key=***)"

    # ---- transport -------------------------------------------------------
    def _urllib_transport(self, method, url, headers, body):
        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                return resp.status, (json.loads(raw) if raw else {})
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(raw)
            except Exception:
                return e.code, {"msg": raw[:200]}
        except Exception:
            raise MexcError("MEXC-তে সংযোগ হচ্ছে না। ইন্টারনেট/সার্ভার চেক করে আবার চেষ্টা করো।")

    def _call(self, method, url, headers, body=None):
        status, data = self._transport(method, url, headers, body)
        if status == 429:
            raise MexcError(_bn_for_status(429), status=429)
        if status >= 400:
            code = data.get("code") if isinstance(data, dict) else None
            raise MexcError(_bn_for_status(status), code=code, status=status)
        return data

    # ---- spot (v3) -------------------------------------------------------
    def _spot(self, method: str, path: str, params: dict | None = None, signed: bool = True):
        params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        if signed:
            params["timestamp"] = int(time.time() * 1000)
            params.setdefault("recvWindow", 5000)
        query = urllib.parse.urlencode(params)
        if signed:
            query = query + "&signature=" + spot_sign(self._secret, query)
        url = f"{self.spot_base}{path}" + (f"?{query}" if query else "")
        headers = {"Content-Type": "application/json", "User-Agent": "Mozilla/5.0"}
        if self._access:
            headers["X-MEXC-APIKEY"] = self._access
        data = self._call(method, url, headers)
        if isinstance(data, dict) and data.get("code") not in (None, 0, "0"):
            raise MexcError(f"MEXC error {data.get('code')}: তথ্য/permission চেক করো।", code=data.get("code"))
        return data

    def spot_account(self):
        return self._spot("GET", "/api/v3/account")

    def spot_ticker(self, symbol: str):
        return self._spot("GET", "/api/v3/ticker/price", {"symbol": symbol}, signed=False)

    def spot_tickers_24h(self):
        """All spot 24h tickers (public): symbol, lastPrice, priceChangePercent,
        quoteVolume, ... Used for the Mini App market list + symbol picker."""
        return self._spot("GET", "/api/v3/ticker/24hr", {}, signed=False)

    def spot_klines(self, symbol: str, interval: str = "60m", limit: int = 50):
        return self._spot("GET", "/api/v3/klines",
                          {"symbol": symbol, "interval": interval, "limit": limit}, signed=False)

    def spot_place_order(self, *, symbol, side, order_type, quantity=None,
                         quote_order_qty=None, price=None, client_order_id=None):
        params = {"symbol": symbol, "side": side, "type": order_type,
                  "quantity": quantity, "quoteOrderQty": quote_order_qty,
                  "price": price, "newClientOrderId": client_order_id}
        return self._spot("POST", "/api/v3/order", params)

    def spot_cancel_order(self, *, symbol, order_id=None, client_order_id=None):
        return self._spot("DELETE", "/api/v3/order",
                          {"symbol": symbol, "orderId": order_id,
                           "origClientOrderId": client_order_id})

    def spot_open_orders(self, symbol: str | None = None):
        return self._spot("GET", "/api/v3/openOrders", {"symbol": symbol})

    def capital_config(self):
        return self._spot("GET", "/api/v3/capital/config/getall")

    def deposit_address(self, coin: str, network: str | None = None):
        return self._spot("GET", "/api/v3/capital/deposit/address",
                          {"coin": coin, "network": network})

    def deposit_history(self, coin: str | None = None):
        return self._spot("GET", "/api/v3/capital/deposit/hisrec", {"coin": coin})

    def withdraw(self, *, coin, address, amount, network=None, memo=None,
                 withdraw_order_id=None):
        """New withdraw endpoint POST /api/v3/capital/withdraw (SPOT_WITHDRAW_WRITE).
        Caller (service layer) enforces ENABLE_WITHDRAWALS gate + confirm."""
        return self._spot("POST", "/api/v3/capital/withdraw",
                          {"coin": coin, "address": address, "amount": amount,
                           "network": network, "memo": memo,
                           "withdrawOrderId": withdraw_order_id})

    def withdraw_history(self, coin: str | None = None):
        return self._spot("GET", "/api/v3/capital/withdraw/history", {"coin": coin})

    def universal_transfer(self, *, from_type, to_type, asset, amount):
        """SPOT <-> FUTURES transfer. Needs SPOT_TRANSFER_WRITE permission."""
        return self._spot("POST", "/api/v3/capital/transfer",
                          {"fromAccountType": from_type, "toAccountType": to_type,
                           "asset": asset, "amount": amount})

    # ---- futures / contract (v1) ----------------------------------------
    def _contract(self, method: str, path: str, params: dict | None = None, signed: bool = True):
        params = {k: v for k, v in (params or {}).items() if v is not None and v != ""}
        headers = {"Content-Type": "application/json"}
        body = None
        url = f"{self.contract_base}{path}"
        if method in ("GET", "DELETE"):
            param_string = "&".join(
                f"{k}={urllib.parse.quote(str(params[k]), safe='')}" for k in sorted(params))
            if param_string:
                url = url + "?" + param_string
        else:
            body = json.dumps(params, separators=(",", ":")).encode()
            param_string = body.decode()
        if signed:
            ts = int(time.time() * 1000)
            headers["ApiKey"] = self._access
            headers["Request-Time"] = str(ts)
            headers["Signature"] = contract_sign(self._access, self._secret, ts, param_string)
            headers["Recv-Window"] = "10"
        data = self._call(method, url, headers, body)
        if isinstance(data, dict) and data.get("success") is False:
            code = data.get("code")
            raise MexcError(f"MEXC Futures error {code}: permission/KYC/balance চেক করো।", code=code)
        return data.get("data") if isinstance(data, dict) and "data" in data else data

    def futures_assets(self):
        return self._contract("GET", "/api/v1/private/account/assets")

    def futures_positions(self, symbol: str | None = None):
        return self._contract("GET", "/api/v1/private/position/open_positions",
                              {"symbol": symbol})

    def futures_open_orders(self, symbol: str):
        return self._contract("GET", f"/api/v1/private/order/list/open_orders/{symbol}",
                              {"page_num": 1, "page_size": 50})

    def futures_ticker(self, symbol: str):
        return self._contract("GET", "/api/v1/contract/ticker", {"symbol": symbol}, signed=False)

    def futures_tickers(self):
        """All contract tickers (public) when no symbol is given."""
        return self._contract("GET", "/api/v1/contract/ticker", {}, signed=False)

    def futures_contract_detail(self, symbol: str):
        return self._contract("GET", "/api/v1/contract/detail", {"symbol": symbol}, signed=False)

    def futures_change_leverage(self, *, symbol, leverage, position_type, open_type=1,
                                position_id=None):
        params = {"leverage": int(leverage), "openType": int(open_type),
                  "symbol": symbol, "positionType": int(position_type)}
        if position_id:
            params = {"positionId": position_id, "leverage": int(leverage)}
        return self._contract("POST", "/api/v1/private/position/change_leverage", params)

    def futures_place_order(self, *, symbol, side, vol, leverage, open_type=1,
                            order_type=5, price=0, position_id=None, external_oid=None,
                            stop_loss_price=None, take_profit_price=None):
        """side: 1 open long, 2 close short, 3 open short, 4 close long.
        type: 1 limit, 5 market. TP/SL via stopLossPrice/takeProfitPrice (docs-verified fields).
        NOTE: official contract docs still label order endpoints 'Under maintenance';
        live availability depends on the account's Futures API permission (KYC)."""
        params = {"symbol": symbol, "price": price, "vol": vol,
                  "leverage": int(leverage), "side": int(side), "type": int(order_type),
                  "openType": int(open_type), "positionId": position_id,
                  "externalOid": external_oid, "stopLossPrice": stop_loss_price,
                  "takeProfitPrice": take_profit_price}
        return self._contract("POST", "/api/v1/private/order/submit", params)

    def futures_cancel_orders(self, order_ids: list):
        # Body is a JSON list per docs; sign the exact JSON string.
        body = json.dumps(list(order_ids), separators=(",", ":")).encode()
        ts = int(time.time() * 1000)
        headers = {"Content-Type": "application/json", "ApiKey": self._access,
                   "Request-Time": str(ts),
                   "Signature": contract_sign(self._access, self._secret, ts, body.decode())}
        data = self._call("POST", f"{self.contract_base}/api/v1/private/order/cancel",
                          headers, body)
        return data.get("data") if isinstance(data, dict) and "data" in data else data
