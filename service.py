"""Preview + Confirm service layer.

Every money-moving action (spot order, futures order/close, transfer,
withdraw) goes through: preview() -> user sees exact summary -> confirm().
confirm() is single-flight per preview_id: double-tap / double-submit can
never execute twice; the second call returns the first call's result.
Client order ids are derived from preview_id for exchange-side dedupe.
No auto-trading anywhere.
"""
from __future__ import annotations

import math
import os
import threading
import time
import uuid

from mexc_client import MexcClient, MexcError
from store import KeyStore, StoreError

PREVIEW_TTL = 180  # seconds


def fmt(v) -> str:
    """Exact value formatting: never round sub-dollar amounts to zero."""
    try:
        f = float(v)
    except Exception:
        return str(v)
    if f == 0:
        return "0"
    if abs(f) >= 1000:
        return f"{f:,.2f}"
    if abs(f) >= 1:
        return f"{f:.4f}".rstrip("0").rstrip(".")
    return f"{f:.8f}".rstrip("0").rstrip(".")


class Service:
    def __init__(self, store: KeyStore, client_factory=None, enable_withdrawals=None):
        self.store = store
        self._factory = client_factory or (lambda a, s: MexcClient(a, s))
        if enable_withdrawals is None:
            enable_withdrawals = os.environ.get("ENABLE_WITHDRAWALS", "false").lower() == "true"
        self.enable_withdrawals = enable_withdrawals
        self._previews: dict[str, dict] = {}
        self._lock = threading.Lock()
        self._market_cache: tuple[float, list] | None = None  # (ts, rows)

    # ---- account ---------------------------------------------------------
    def client_for(self, telegram_id: int) -> MexcClient:
        keys = self.store.load(telegram_id)
        if not keys:
            raise MexcError("আগে MEXC API Key connect করো।")
        return self._factory(keys[0], keys[1])

    def connect(self, telegram_id: int, access_key: str, secret_key: str) -> dict:
        # Validate the key with a read-only call before saving.
        client = self._factory(access_key.strip(), secret_key.strip())
        account = client.spot_account()
        self.store.save(telegram_id, access_key, secret_key)
        balances = [b for b in account.get("balances", [])
                    if float(b.get("free", 0) or 0) > 0 or float(b.get("locked", 0) or 0) > 0]
        return {"connected": True, "assets_with_balance": len(balances)}

    # ---- read views --------------------------------------------------------
    def home(self, telegram_id: int) -> dict:
        if not self.store.connected(telegram_id):
            return {"connected": False, "withdrawals_enabled": self.enable_withdrawals}
        c = self.client_for(telegram_id)
        spot = c.spot_account()
        balances = [{"asset": b["asset"], "free": b.get("free"), "locked": b.get("locked")}
                    for b in spot.get("balances", [])
                    if float(b.get("free", 0) or 0) > 0 or float(b.get("locked", 0) or 0) > 0]
        futures, positions, futures_error = None, [], None
        try:
            futures = c.futures_assets()
            positions = c.futures_positions() or []
        except MexcError as e:
            futures_error = e.bn
        return {"connected": True, "withdrawals_enabled": self.enable_withdrawals,
                "spot_balances": self._valued_balances(balances), "futures_assets": futures,
                "positions": positions, "futures_error": futures_error}


    def _valued_balances(self, balances):
        """Add USDT value per spot asset using cached public tickers."""
        prices = {}
        try:
            for r in self.market_list("", 200)["markets"]:
                prices[r["base"]] = float(r["price"] or 0)
        except Exception:
            pass
        out = []
        for b in balances:
            qty = float(b.get("free") or 0) + float(b.get("locked") or 0)
            price = 1.0 if b["asset"] == "USDT" else prices.get(b["asset"])
            row = dict(b)
            row["price_usdt"] = price
            row["value_usdt"] = qty * price if price else None
            out.append(row)
        out.sort(key=lambda x: x["value_usdt"] or 0, reverse=True)
        return out

    def chart(self, symbol: str = "BTC_USDT", interval: str = "15m") -> dict:
        """Live candles + simple technical analysis (EMA/RSI/trend score).

        Analysis is an indicator summary, not a prediction guarantee.
        """
        spot_symbol = str(symbol or "BTC_USDT").replace("_", "").upper()
        if interval not in ("5m", "15m", "60m", "4h", "1d"):
            interval = "15m"
        raw = self._factory("", "").spot_klines(spot_symbol, interval, 100)
        candles = [{"t": int(k[0]), "o": float(k[1]), "h": float(k[2]),
                    "l": float(k[3]), "c": float(k[4]), "v": float(k[5])}
                   for k in raw if len(k) >= 6]
        closes = [c["c"] for c in candles]
        def ema(vals, n):
            if not vals:
                return None
            k = 2 / (n + 1); e = vals[0]
            for v in vals[1:]:
                e = v * k + e * (1 - k)
            return e
        def rsi(vals, n=14):
            if len(vals) <= n:
                return None
            gains = losses = 0.0
            for i in range(-n, 0):
                d = vals[i] - vals[i - 1]
                gains += max(d, 0); losses += max(-d, 0)
            if losses == 0:
                return 100.0
            return 100 - 100 / (1 + (gains / n) / (losses / n))
        last = closes[-1] if closes else None
        e9, e21, r = ema(closes, 9), ema(closes, 21), rsi(closes)
        score = 50.0
        if e9 and e21:
            score += 18 if e9 > e21 else -18
        if last and e21:
            score += 10 if last > e21 else -10
        if r is not None:
            score += (r - 50) * 0.35
        if len(closes) >= 20:
            score += max(-12, min(12, (closes[-1] / closes[-20] - 1) * 300))
        # MACD + volume + short momentum for 5-10 minute outlook
        macd = hist = None
        if len(closes) >= 35:
            def ema_series(vals, n):
                k = 2 / (n + 1); e = vals[0]; out = [e]
                for v in vals[1:]:
                    e = v * k + e * (1 - k); out.append(e)
                return out
            e12, e26 = ema_series(closes, 12), ema_series(closes, 26)
            macd_line = [a - b for a, b in zip(e12, e26)]
            signal = ema_series(macd_line, 9)
            macd, hist = macd_line[-1], macd_line[-1] - signal[-1]
            score += 10 if hist > 0 else -10
        vols = [c["v"] for c in candles]
        vol_ratio = None
        if len(vols) >= 20 and sum(vols[-20:-5]) > 0:
            vol_ratio = (sum(vols[-5:]) / 5) / (sum(vols[-20:-5]) / 15)
            if vol_ratio > 1.3 and len(closes) >= 6:
                score += 6 if closes[-1] > closes[-6] else -6
        mom5 = (closes[-1] / closes[-6] - 1) * 100 if len(closes) >= 6 else None
        if mom5 is not None:
            score += max(-10, min(10, mom5 * 8))
        up = max(5, min(95, round(score)))
        reasons = []
        if e9 and e21:
            reasons.append("EMA9 > EMA21, short trend up" if e9 > e21 else "EMA9 < EMA21, short trend down")
        if hist is not None:
            reasons.append("MACD histogram positive" if hist > 0 else "MACD histogram negative")
        if r is not None:
            reasons.append(f"RSI {r:.0f}" + (" (overbought risk)" if r > 70 else " (oversold)" if r < 30 else ""))
        if vol_ratio:
            reasons.append(f"Volume {vol_ratio:.1f}x average")
        if mom5 is not None:
            reasons.append(f"Last 5 candles momentum {mom5:+.2f}%")
        return {"symbol": spot_symbol, "interval": interval, "candles": candles,
                "macd_hist": hist, "vol_ratio": vol_ratio, "mom5_pct": mom5,
                "reasons": reasons, "outlook": "next 5-10 minutes",
                "last": last, "ema9": e9, "ema21": e21, "rsi": r,
                "support": min((c["l"] for c in candles[-30:]), default=None),
                "resistance": max((c["h"] for c in candles[-30:]), default=None),
                "up_pct": up, "down_pct": 100 - up,
                "trend": "Up" if up >= 55 else ("Down" if up <= 45 else "Sideways")}

    def market(self, symbol: str) -> dict:
        spot_symbol = symbol.replace("_", "").upper()
        fut_symbol = symbol.upper() if "_" in symbol else spot_symbol.replace("USDT", "_USDT")
        anon = self._factory("", "")
        out = {"symbol": spot_symbol}
        try:
            out["spot_price"] = anon.spot_ticker(spot_symbol).get("price")
        except MexcError as e:
            out["spot_error"] = e.bn
        try:
            t = anon.futures_ticker(fut_symbol)
            out["futures"] = t[0] if isinstance(t, list) and t else t
        except MexcError as e:
            out["futures_error"] = e.bn
        return out

    def coin_networks(self, telegram_id: int, coin: str) -> dict:
        coin = str(coin or "USDT").upper()
        fallback = {"USDT": ["TRC20", "BEP20(BSC)", "ERC20", "SOL", "Arbitrum One"],
                    "BTC": ["BTC", "BEP20(BSC)", "ERC20"],
                    "ETH": ["ERC20", "BEP20(BSC)", "Arbitrum One"]}
        try:
            rows = self.client_for(telegram_id).capital_config() or []
            for r in rows:
                if str(r.get("coin", "")).upper() == coin:
                    nets = [{"network": n.get("network"),
                             "deposit": n.get("depositEnable"),
                             "withdraw": n.get("withdrawEnable"),
                             "fee": n.get("withdrawFee"),
                             "min_withdraw": n.get("withdrawMin")}
                            for n in r.get("networkList") or []]
                    if nets:
                        return {"coin": coin, "networks": nets}
        except Exception:
            pass
        return {"coin": coin, "networks": [{"network": n} for n in
                fallback.get(coin, ["ERC20", "BEP20(BSC)", "TRC20"])]}

    def deposit_address(self, telegram_id: int, coin: str, network: str | None):
        return self.client_for(telegram_id).deposit_address(coin.upper(), network or None)

    # ---- Mini App views ----------------------------------------------------
    def status(self, telegram_id: int) -> dict:
        return {"connected": self.store.connected(telegram_id),
                "withdrawals_enabled": self.enable_withdrawals,
                "encryption_ready": self.store.encryption_ready}

    def disconnect(self, telegram_id: int) -> dict:
        self.store.delete(telegram_id)
        return {"disconnected": True, "connected": False}

    @staticmethod
    def _futures_usdt(assets) -> dict:
        rows = assets if isinstance(assets, list) else []
        row = next((a for a in rows if str(a.get("currency", "")).upper() == "USDT"), {})
        return {"available": row.get("availableBalance"),
                "frozen": row.get("frozenBalance"),
                "position_margin": row.get("positionMargin"),
                "equity": row.get("equity", row.get("availableBalance"))}

    def _enrich_positions(self, c, positions) -> list:
        """Add mark price + estimated unrealised PnL (best effort).

        PnL field in the official position response is unclear, so estimate:
        (mark - entry) * vol * contractSize, sign by direction. If any input
        is missing the estimate is None and the UI shows entry/realised only.
        """
        out = []
        for p in positions or []:
            row = dict(p)
            row["mark_price"] = None
            row["pnl_est"] = None
            try:
                t = c.futures_ticker(p["symbol"])
                t = t[0] if isinstance(t, list) and t else t
                mark = float(t.get("fairPrice") or t.get("lastPrice") or 0) or None
                row["mark_price"] = mark
                detail = c.futures_contract_detail(p["symbol"])
                d = detail[0] if isinstance(detail, list) and detail else detail
                size = float(d.get("contractSize") or 0)
                entry = float(p.get("holdAvgPrice") or 0)
                vol = float(p.get("holdVol") or 0)
                if mark and size and entry and vol:
                    sign = 1 if int(p.get("positionType", 1)) == 1 else -1
                    row["pnl_est"] = sign * (mark - entry) * vol * size
            except Exception:
                pass  # enrichment only; never break the positions view
            out.append(row)
        return out

    def home_summary(self, telegram_id: int) -> dict:
        """Home screen: connection, balance summary, positions. Extends home()."""
        data = self.home(telegram_id)
        if not data.get("connected"):
            return data
        spot_usdt = sum(float(b.get("value_usdt") or 0) for b in data["spot_balances"])
        fut = self._futures_usdt(data.get("futures_assets"))
        data["summary"] = {
            "spot_usdt": spot_usdt,
            "futures_usdt_available": fut["available"],
            "futures_usdt_equity": fut["equity"],
            "positions_count": len(data.get("positions") or []),
        }
        try:
            data["positions"] = self._enrich_positions(
                self.client_for(telegram_id), data.get("positions"))
        except Exception:
            pass
        return data

    def market_list(self, query: str = "", limit: int = 50) -> dict:
        """Public spot market list (USDT pairs), cached 15s to respect limits."""
        now = time.time()
        with self._lock:
            cache = self._market_cache
        if not cache or now - cache[0] > 4:
            raw = self._factory("", "").spot_tickers_24h()
            rows = []
            for r in raw if isinstance(raw, list) else []:
                symbol = str(r.get("symbol", "")).upper()
                if not symbol.endswith("USDT") or len(symbol) <= 4:
                    continue
                rows.append({
                    "symbol": symbol, "base": symbol[:-4],
                    "price": r.get("lastPrice"),
                    "change_pct": (float(r["priceChangePercent"]) * 100 if r.get("priceChangePercent") is not None else None),
                    "quote_volume": r.get("quoteVolume"),
                    "high": r.get("highPrice"), "low": r.get("lowPrice"),
                })
            rows.sort(key=lambda x: float(x["quote_volume"] or 0), reverse=True)
            with self._lock:
                self._market_cache = (now, rows)
            cache = self._market_cache
        rows = cache[1]
        q = (query or "").strip().upper()
        if q:
            rows = [r for r in rows if q in r["symbol"] or q in r["base"]]
        return {"markets": rows[:max(1, min(int(limit or 50), 200))],
                "total": len(rows)}

    def spot_view(self, telegram_id: int, symbol: str = "BTCUSDT") -> dict:
        symbol = str(symbol or "BTCUSDT").replace("_", "").upper()
        out = {"symbol": symbol, "connected": self.store.connected(telegram_id),
               "price": None, "balances": [], "open_orders": []}
        anon = self._factory("", "")
        try:
            out["price"] = anon.spot_ticker(symbol).get("price")
        except MexcError as e:
            out["price_error"] = e.bn
        if out["connected"]:
            c = self.client_for(telegram_id)
            account = c.spot_account()
            out["balances"] = self._valued_balances([
                {"asset": b["asset"], "free": b.get("free"), "locked": b.get("locked")}
                for b in account.get("balances", [])
                if float(b.get("free", 0) or 0) > 0 or float(b.get("locked", 0) or 0) > 0])
            try:
                out["open_orders"] = c.spot_open_orders(symbol) or []
            except MexcError as e:
                out["orders_error"] = e.bn
        return out

    def futures_view(self, telegram_id: int, symbol: str = "BTC_USDT") -> dict:
        symbol = str(symbol or "BTC_USDT").upper()
        if "_" not in symbol:
            symbol = symbol.replace("USDT", "_USDT")
        out = {"symbol": symbol, "connected": self.store.connected(telegram_id),
               "price": None, "usdt": None, "positions": [], "open_orders": []}
        anon = self._factory("", "")
        try:
            t = anon.futures_ticker(symbol)
            t = t[0] if isinstance(t, list) and t else t
            out["price"] = t.get("lastPrice")
            out["fair_price"] = t.get("fairPrice")
            out["change_pct"] = t.get("riseFallRate")
        except MexcError as e:
            out["price_error"] = e.bn
        if out["connected"]:
            c = self.client_for(telegram_id)
            try:
                out["usdt"] = self._futures_usdt(c.futures_assets())
                out["positions"] = self._enrich_positions(c, c.futures_positions() or [])
            except MexcError as e:
                out["futures_error"] = e.bn
            try:
                orders = c.futures_open_orders(symbol)
                out["open_orders"] = orders if isinstance(orders, list) else \
                    (orders.get("resultList") or orders.get("list") or [])
            except MexcError as e:
                out["orders_error"] = e.bn
        return out

    # ---- preview / confirm -------------------------------------------------
    def preview(self, telegram_id: int, kind: str, params: dict) -> dict:
        summary, action = self._build(telegram_id, kind, params or {})
        pid = uuid.uuid4().hex
        with self._lock:
            self._previews[pid] = {"telegram_id": telegram_id, "kind": kind,
                                   "action": action, "summary": summary,
                                   "status": "pending", "result": None,
                                   "created": time.time()}
        return {"preview_id": pid, "kind": kind, "summary": summary,
                "expires_in": PREVIEW_TTL}

    def confirm(self, telegram_id: int, preview_id: str) -> dict:
        with self._lock:
            p = self._previews.get(preview_id)
            if not p or p["telegram_id"] != telegram_id:
                raise MexcError("Preview পাওয়া যাচ্ছে না। আবার preview নাও।")
            if p["status"] == "done":
                return {"status": "done", "duplicate_blocked": True, "result": p["result"]}
            if p["status"] == "executing":
                return {"status": "executing", "duplicate_blocked": True,
                        "message": "অর্ডারটা ইতিমধ্যে পাঠানো হচ্ছে, আবার চাপ দিও না।"}
            if time.time() - p["created"] > PREVIEW_TTL:
                p["status"] = "expired"
                raise MexcError("Preview-এর সময় শেষ। দাম বদলে যেতে পারে, আবার preview নাও।")
            p["status"] = "executing"
        try:
            result = p["action"](preview_id)
        except Exception:
            with self._lock:
                p["status"] = "failed"
            raise
        with self._lock:
            p["status"] = "done"
            p["result"] = result
        return {"status": "done", "duplicate_blocked": False, "result": result}

    # ---- action builders ---------------------------------------------------
    def _build(self, telegram_id: int, kind: str, q: dict):
        c = self.client_for(telegram_id)

        if kind == "spot_order":
            symbol = str(q["symbol"]).replace("_", "").upper()
            side = str(q["side"]).upper()
            otype = str(q.get("type", "MARKET")).upper()
            if side not in ("BUY", "SELL") or otype not in ("MARKET", "LIMIT"):
                raise MexcError("Side/Type ঠিক নেই।")
            price = q.get("price")
            qty, quote = q.get("quantity"), q.get("quoteOrderQty")
            if otype == "LIMIT" and not price:
                raise MexcError("Limit অর্ডারে price লাগবে।")
            if not qty and not quote:
                raise MexcError("পরিমাণ দাও।")
            live = c.spot_ticker(symbol).get("price")
            summary = (f"Spot {side} {symbol}\nType: {otype}"
                       + (f"\nপরিমাণ: {fmt(quote)} USDT" if quote else f"\nপরিমাণ: {fmt(qty)}")
                       + (f"\nLimit price: {fmt(price)}" if price else "")
                       + f"\nএখনকার দাম: {fmt(live)} USDT")
            def action(pid):
                return c.spot_place_order(symbol=symbol, side=side, order_type=otype,
                                          quantity=qty, quote_order_qty=quote, price=price,
                                          client_order_id="mx" + pid[:30])
            return summary, action

        if kind in ("futures_open", "futures_close"):
            symbol = str(q["symbol"]).upper()
            if "_" not in symbol:
                symbol = symbol.replace("USDT", "_USDT")
            leverage = int(q.get("leverage", 10))
            open_type = int(q.get("open_type", 1))
            ticker = c.futures_ticker(symbol)
            t = ticker[0] if isinstance(ticker, list) and ticker else ticker
            live = float(t.get("lastPrice") or t.get("fairPrice") or 0)
            if kind == "futures_open":
                direction = str(q.get("direction", "long")).lower()
                side = 1 if direction == "long" else 3
                amount_usdt = float(q.get("amount_usdt") or 0)
                vol = q.get("vol")
                if not vol:
                    detail = c.futures_contract_detail(symbol)
                    d = detail[0] if isinstance(detail, list) and detail else detail
                    contract_size = float(d.get("contractSize") or 0)
                    if not contract_size or not live or amount_usdt <= 0:
                        raise MexcError("Contract তথ্য পাওয়া যাচ্ছে না। সরাসরি vol (contract সংখ্যা) দাও।")
                    vol = math.floor(amount_usdt * leverage / (live * contract_size))
                    if vol < 1:
                        raise MexcError("পরিমাণ খুব কম, অন্তত ১টা contract হবে এমন amount দাও।")
                summary = (f"Futures {'LONG' if side == 1 else 'SHORT'} {symbol}\n"
                           f"Margin: {fmt(amount_usdt)} USDT · Leverage: {leverage}x\n"
                           f"Contract (vol): {vol}\nএখনকার দাম: {fmt(live)} USDT"
                           + (f"\nTP: {fmt(q['take_profit_price'])}" if q.get("take_profit_price") else "")
                           + (f"\nSL: {fmt(q['stop_loss_price'])}" if q.get("stop_loss_price") else ""))
                def action(pid):
                    # Set leverage first (no-position form), then submit market order.
                    try:
                        c.futures_change_leverage(symbol=symbol, leverage=leverage,
                                                  position_type=1 if side == 1 else 2,
                                                  open_type=open_type)
                    except MexcError:
                        pass  # order itself carries leverage for isolated; surface order result
                    return {"order_id": c.futures_place_order(
                        symbol=symbol, side=side, vol=vol, leverage=leverage,
                        open_type=open_type, order_type=5, price=0,
                        external_oid="mx" + pid[:30],
                        stop_loss_price=q.get("stop_loss_price"),
                        take_profit_price=q.get("take_profit_price"))}
                return summary, action
            # close
            position_id = q.get("position_id")
            positions = c.futures_positions(symbol) or []
            pos = next((p for p in positions
                        if str(p.get("positionId")) == str(position_id)), None)
            if not pos:
                raise MexcError("এই position আর খোলা নেই। Positions refresh করো।")
            side = 4 if int(pos.get("positionType", 1)) == 1 else 2
            vol = q.get("vol") or pos.get("holdVol")
            summary = (f"Futures position বন্ধ: {symbol}\n"
                       f"{'LONG' if side == 4 else 'SHORT'} · vol {fmt(vol)}\n"
                       f"Entry: {fmt(pos.get('holdAvgPrice'))} · এখনকার দাম: {fmt(live)} USDT")
            def action(pid):
                return {"order_id": c.futures_place_order(
                    symbol=symbol, side=side, vol=vol,
                    leverage=int(pos.get("leverage") or leverage),
                    open_type=int(pos.get("openType") or open_type),
                    order_type=5, price=0, position_id=pos.get("positionId"),
                    external_oid="mx" + pid[:30])}
            return summary, action

        if kind == "spot_cancel":
            symbol = str(q["symbol"]).replace("_", "").upper()
            order_id = q.get("order_id")
            if not order_id:
                raise MexcError("কোন অর্ডার বাতিল করবে বোঝা যাচ্ছে না।")
            summary = f"Spot অর্ডার বাতিল: {symbol}\nOrder ID: {order_id}"
            return summary, lambda pid: c.spot_cancel_order(
                symbol=symbol, order_id=order_id)

        if kind == "futures_cancel":
            order_ids = q.get("order_ids") or ([q["order_id"]] if q.get("order_id") else [])
            if not order_ids:
                raise MexcError("কোন অর্ডার বাতিল করবে বোঝা যাচ্ছে না।")
            summary = ("Futures অর্ডার বাতিল:\n"
                       + "\n".join(f"Order ID: {i}" for i in order_ids))
            return summary, lambda pid: {"cancelled": c.futures_cancel_orders(order_ids)}

        if kind == "transfer":
            from_type = str(q["from"]).upper()
            to_type = "FUTURES" if from_type == "SPOT" else "SPOT"
            asset, amount = str(q.get("asset", "USDT")).upper(), q["amount"]
            summary = f"Transfer {fmt(amount)} {asset}\n{from_type} → {to_type}"
            return summary, lambda pid: c.universal_transfer(
                from_type=from_type, to_type=to_type, asset=asset, amount=amount)

        if kind == "withdraw":
            if not self.enable_withdrawals:
                raise MexcError("Withdraw এখন বন্ধ আছে (ENABLE_WITHDRAWALS=false)। "
                                "নিরাপত্তার জন্য API Key-তে Withdraw permission OFF রাখাই ভালো।")
            coin = str(q["coin"]).upper()
            network, address, amount = q.get("network"), str(q["address"]).strip(), q["amount"]
            if len(address) < 10:
                raise MexcError("Withdraw address ঠিক মনে হচ্ছে না।")
            summary = (f"⚠️ Withdraw {fmt(amount)} {coin}\nNetwork: {network or 'default'}\n"
                       f"Address: {address}"
                       + (f"\nMemo: {q['memo']}" if q.get("memo") else "")
                       + "\nভুল address/network হলে টাকা ফেরত আসবে না।")
            return summary, lambda pid: c.withdraw(
                coin=coin, address=address, amount=amount, network=network,
                memo=q.get("memo"), withdraw_order_id="mx" + pid[:30])

        raise MexcError("এই কাজটা চেনা যাচ্ছে না।")
