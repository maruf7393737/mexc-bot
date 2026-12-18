"""Binance P2P public ads viewer (read-only).

Uses Binance's public P2P ad search endpoint to list live Buy/Sell ads
(price, limits, available, merchant, payment methods). No API key needed
and no order is placed here: tapping Buy/Sell opens Binance P2P, where the
user logs in and completes the trade themselves.
"""
from __future__ import annotations

import json
import time
import urllib.request

from mexc_client import MexcError

SEARCH_URL = "https://p2p.binance.com/bapi/c2c/v2/friendly/c2c/adv/search"
ASSETS = {"USDT", "USDC", "BTC", "ETH", "BNB", "FDUSD"}
_CACHE = {}
FIATS = {"BDT", "USD", "EUR", "GBP", "INR", "PKR", "NGN", "AED"}


def search_ads(asset="USDT", fiat="BDT", trade_type="BUY", pay_types=None,
               amount=None, rows=20, merchant_only=False):
    asset = str(asset or "USDT").upper()
    fiat = str(fiat or "BDT").upper()
    trade_type = str(trade_type or "BUY").upper()
    if asset not in ASSETS:
        raise MexcError("এই coin P2P-তে নেই।")
    if fiat not in FIATS:
        raise MexcError("এই currency P2P-তে নেই।")
    if trade_type not in ("BUY", "SELL"):
        raise MexcError("Buy বা Sell বেছে নাও।")
    payload = {
        "asset": asset, "fiat": fiat, "merchantCheck": bool(merchant_only), "page": 1,
        "payTypes": [str(p) for p in (pay_types or []) if p],
        "publisherType": "merchant" if merchant_only else None, "rows": max(1, min(int(rows or 20), 20)),
        "tradeType": trade_type,
    }
    if amount:
        try:
            payload["transAmount"] = float(amount)
        except (TypeError, ValueError):
            raise MexcError("Amount ঠিকমতো দাও।")
    key = (asset, fiat, trade_type, tuple(payload["payTypes"]),
           payload.get("transAmount"), bool(merchant_only))
    hit = _CACHE.get(key)
    if hit and time.time() - hit[0] < 30:
        return hit[1]
    req = urllib.request.Request(
        SEARCH_URL, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json",
                 "User-Agent": "Mozilla/5.0"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            data = json.loads(r.read() or b"{}")
    except Exception:
        raise MexcError("P2P ads আনা যাচ্ছে না, একটু পরে আবার চেষ্টা করো।")
    ads = []
    for item in data.get("data") or []:
        adv = item.get("adv") or {}
        user = item.get("advertiser") or {}
        ads.append({
            "price": adv.get("price"),
            "available": adv.get("tradableQuantity") or adv.get("surplusAmount"),
            "min": adv.get("minSingleTransAmount"),
            "max": adv.get("maxSingleTransAmount"),
            "pay_time_limit": adv.get("payTimeLimit"),
            "methods": [m.get("tradeMethodName") or m.get("payType")
                        for m in adv.get("tradeMethods") or []],
            "merchant": user.get("nickName") or "—",
            "trades": user.get("monthOrderCount"),
            "completion": user.get("monthFinishRate"),
            "positive": user.get("positiveRate"),
            "merchant_type": user.get("userType"),
            "active_seconds": user.get("activeTimeInSecond"),
        })
    result = {"asset": asset, "fiat": fiat, "trade_type": trade_type, "ads": ads}
    _CACHE[key] = (time.time(), result)
    if len(_CACHE) > 64:
        _CACHE.clear()
    return result
