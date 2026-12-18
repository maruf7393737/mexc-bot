# MEXC Mini App (v1, Mini App-first)

নিজের ব্যবহারের জন্য আলাদা নতুন বট। Binance wallet বটের সাথে এর কোনো সম্পর্ক নেই।
**সবকিছু Telegram Mini App-এর ভিতরে** — বটে /start দিলে শুধু একটা বড়
"🚀 MEXC Mini App খোলো" বাটন আসবে, বাকি সব (Connect, Spot, Futures, Wallet,
Market, Settings) অ্যাপের ভিতরে।

## 📱 Mini App স্ক্রিন

- **Home** — connect অবস্থা, মোট USDT (Spot + Futures), খোলা positions (PnL estimate-সহ), quick tiles
- **Connect** — Sign Up / Login (MEXC-এর অফিসিয়াল পেজ), API Key connect/disconnect
- **Spot** — coin search, live দাম, Buy/Sell, Market/Limit, balance, খোলা orders + বাতিল
- **Futures** — USDT balance, positions (entry/mark/PnL/leverage) + Close, leverage chips, Long/Short, TP/SL, খোলা orders
- **Wallet** — Deposit address + copy, Spot ⇄ Futures transfer, Withdraw (default বন্ধ, locked অবস্থা দেখায়)
- **Market** — live ticker list (দাম + ২৪ঘণ্টা %), search, ট্যাপ করলে Spot/Futures trade-এ যায়
- **Settings/Help** — connection অবস্থা, API Key বানানোর বাংলা ধাপ, KYC নোট

সব trade/cancel/withdraw-এ **Preview → Confirm** বাধ্যতামূলক। Double-tap-এ
দুটো অর্ডার যাবে না (single-flight + client order id dedupe)। Auto-trading নেই।

## 🔐 Login / Sign Up নিয়ে পরিষ্কার কথা (বাংলা)

- অ্যাপের ভিতরে **email/password দিয়ে login বা signup নেই, কখনো হবেও না।**
  অ্যাপ MEXC password চাইবে না, নেবে না, সেভও করবে না।
- **Sign Up** বাটন MEXC-এর অফিসিয়াল পেজ খুলবে (`MEXC_SIGNUP_URL`, default https://www.mexc.com/register)।
- **Login** বাটন MEXC-এর অফিসিয়াল login পেজ খুলবে (`MEXC_LOGIN_URL`, default https://www.mexc.com/login)।
  সেখানে **captcha আর 2FA তুমি নিজে দেবে** — অ্যাপ password/captcha/2FA কিছুই দেখবে না।
- অ্যাকাউন্ট connect হয় শুধু **MEXC API Access Key + Secret Key** দিয়ে।
  Key encrypted (Fernet) সেভ থাকে, log-এ যায় না, ফেরত দেখানো হয় না।
- **Withdraw default বন্ধ** (`ENABLE_WITHDRAWALS=false`)। API Key বানানোর সময়
  **Withdraw permission OFF** রাখাই সবচেয়ে নিরাপদ।

## MEXC API Key বানানো (ধাপে ধাপে)

1. MEXC-তে Login করো (captcha/2FA নিজে দাও), Futures ব্যবহার করলে **KYC complete**
   থাকতে হবে — Futures API KYC ছাড়া কাজ করে না।
2. Profile → **API Management** → Create API Key।
3. Permission দাও:
   - ✅ Spot: View account details, View order details, Trade (spot trade চাইলে)
   - ✅ Futures: View account details, View order details, **Order placing**
   - ❌ **Withdraw: OFF** (একদম দিও না)
   - Transfer (Spot ⇄ Futures) চাইলে Transfer permission আলাদা করে ভেবে দাও।
4. Note-এ নাম দাও (যেমন `mexc-mini-app`)। IP whitelist দিলে সবচেয়ে ভালো, কিন্তু
   সার্ভারের IP বদলালে key কাজ বন্ধ করে দেবে — DeployVera-তে IP স্থির কিনা আগে
   নিশ্চিত হও। IP না বাঁধলে key ৯০ দিনে expire হয়, renew করতে হয়।
5. Access Key + Secret Key Mini App-এর **Connect** স্ক্রিনে বসাও। Secret Key আর
   কোথাও পাঠিও না, screenshot-এও না।

## 🤖 BotFather ধাপ (তুমি পরে করবে)

1. Telegram-এ **@BotFather** → `/newbot` → নাম + username দিয়ে নতুন বট বানাও।
2. BotFather যে **token** দেবে সেটা `.env`-এর `TELEGRAM_BOT_TOKEN`-এ বসবে
   (chat-এ paste কোরো না, নিরাপদভাবে দাও)।
3. Deploy হওয়ার পর Mini App-এর public HTTPS URL `.env`-এর `WEBAPP_URL`-এ বসাও
   (যেমন `https://your-app.example/app`)। HTTPS ছাড়া Telegram Mini App খুলবে না।
4. Menu button: app চালু হলেই কোড নিজে `setChatMenuButton` দিয়ে chat-এর menu
   button-এ Mini App বসিয়ে দেয়। চাইলে BotFather থেকেও করা যায়:
   `/mybots` → বট → Bot Settings → Menu Button → একই URL।
5. তারপর বটে `/start` → বড় বাটনে Mini App খুলবে।

`WEBAPP_URL` না থাকলে বট পুরোনো chat-menu fallback দেখাবে — Mini App চালু
করতে URL-টা বসানোই আসল ধাপ।

## চালানো (local)

```bash
cd mexc-bot
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env
# .env-এ ENCRYPTION_KEY বসাও:
.venv/bin/python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
.venv/bin/python app.py
```

- Token ছাড়া শুধু Mini App চলবে `http://localhost:8080/app`
  (local test-এ `ALLOW_DEV_USER=true`)।
- টেস্ট: `.venv/bin/python -m unittest discover -s tests -v`
  (সব offline/mock, আসল MEXC call নেই)।

## Env vars

| Var | কাজ |
|---|---|
| `TELEGRAM_BOT_TOKEN` | নতুন বটের token (BotFather, পরে বসবে) |
| `ENCRYPTION_KEY` | Fernet key, API Key encrypted রাখতে (না থাকলে connect বন্ধ) |
| `WEBAPP_URL` | Mini App-এর public HTTPS URL (deploy-এর পর) |
| `MEXC_SIGNUP_URL` / `MEXC_LOGIN_URL` | অফিসিয়াল MEXC পেজ (referral link চাইলে signup-এ বসাও) |
| `ENABLE_WITHDRAWALS` | `false`-ই রাখো |
| `PORT`, `DB_PATH` | server port, SQLite ফাইলের জায়গা |
| `ALLOW_DEV_USER`, `DEV_TELEGRAM_ID` | শুধু local dev, production-এ কখনো true নয় |

## DeployVera নোট (কোনো VPS নেই)

- এই বট এখনো কোথাও deploy হয়নি। Binance বটের মতো DeployVera-তেই চলবে —
  আলাদা VPS/server credential বলে কিছু নেই।
- একটাই Python app: `python3 app.py`, port `PORT` env থেকে। Dependency শুধু `cryptography`।
- ⚠️ **Storage wipe সতর্কতা:** DeployVera redeploy-এ ফাইল মুছে যেতে পারে।
  `data/mexc_bot.db` (encrypted key) হারালে আবার connect করতে হবে। Public
  ব্যবহারের আগে encrypted DB-র backup ব্যবস্থা যোগ করতে হবে।
- `ENCRYPTION_KEY` হারালে সেভ করা key আর পড়া যাবে না — key-টা নিরাপদ জায়গায়
  আলাদা করে রাখো, কোডে/চ্যাটে নয়।

## Verified vs TODO

Official docs থেকে যাচাই করা (2026-12-18):
- Spot v3 signing (HMAC-SHA256, `X-MEXC-APIKEY`, timestamp/recvWindow), account,
  order, openOrders, ticker/price, ticker/24hr, deposit address, withdraw,
  universal transfer: https://mexcdevelop.github.io/apidocs/spot_v3_en/
- Contract v1 signing (headers `ApiKey`/`Request-Time`/`Signature`), assets,
  open positions, open orders, change leverage, order submit (side 1/2/3/4,
  type 5=market, `stopLossPrice`/`takeProfitPrice`, `externalOid`), cancel:
  https://mexcdevelop.github.io/apidocs/contract_v1_en/
- Telegram initData HMAC যাচাই প্রতিটা API request-এ; ভুল initData = 401 (টেস্টে যাচাই)।

TODO / live যাচাই বাকি (আসল key ছাড়া যাচাই সম্ভব নয়, MEXC-তে sandbox নেই):
- ⚠️ Official contract docs-এ order endpoint এখনো "Under maintenance" লেখা;
  Futures API KYC অ্যাকাউন্টের জন্য চালু, কিন্তু তোমার অ্যাকাউন্টে order placing
  permission সত্যিই কাজ করে কিনা **প্রথম live test-এ ছোট amount** দিয়ে যাচাই করতে হবে।
- Market order-এ `price: 0` পাঠানো হচ্ছে (docs-এ price mandatory, market-এ মান
  অনিশ্চিত) — live reject হলে ticker price পাঠাতে হবে।
- Futures PnL: position response-এ unrealised PnL field docs-এ স্পষ্ট নয়, তাই
  অ্যাপে mark price থেকে **estimate** দেখানো হয়; live response দেখে ঠিক করা যাবে।
- Deposit address-এর permission SPOT_WITHDRAW_READ — key-তে ওই read permission
  না থাকলে অ্যাপ MEXC app থেকে address নিতে বলবে।
- **Phone tap-path** (আসল Telegram-এ বাটন/Mini App) token + deploy ছাড়া যাচাই হয়নি।

## ফাইল

- `app.py` — entry point (Mini App server + bot polling)
- `bot.py` — Telegram বট, Mini App-first /start (fallback menu শুধু WEBAPP_URL ছাড়া)
- `webapp.py` + `static/index.html` — Mini App server/API + পুরো UI
- `service.py` — preview/confirm, idempotency, withdraw gate, screen views
- `mexc_client.py` — MEXC spot+futures client, signing, Bengali errors, 429-এ থামে
- `store.py` — SQLite + Fernet encrypted key storage
- `tests/test_all.py` — offline mock টেস্ট
- `HANDOVER.md` — অন্য agent/Muse-এর জন্য handover নোট
