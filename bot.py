# -*- coding: utf-8 -*-
import os, io, json, csv, time, threading
import requests
from datetime import datetime, timedelta
from statistics import NormalDist
from flask import Flask, request, jsonify, send_from_directory, Response

TOKEN = os.environ.get("BOT_TOKEN", "")
WEBAPP_URL = os.environ.get("WEBAPP_URL", "https://moy-bot-sbet.onrender.com")
TG = "https://api.telegram.org/bot" + TOKEN
DATA_FILE = "data.json"
GR = 31.1035  # граммов в тройской унции

PREMIUM_PRICE = 25   # звёзд
PREMIUM_DAYS = 30    # дней подписки

app = Flask(__name__)

CRYPTOS = {
    "BTC": ("bitcoin", "Биткоин"), "ETH": ("ethereum", "Эфириум"),
    "BNB": ("binancecoin", "BNB"), "SOL": ("solana", "Solana"),
    "XRP": ("ripple", "XRP"), "ADA": ("cardano", "Cardano"),
    "DOGE": ("dogecoin", "Dogecoin"), "TON": ("the-open-network", "Toncoin"),
    "TRX": ("tron", "TRON"), "DOT": ("polkadot", "Polkadot"),
    "LTC": ("litecoin", "Litecoin"), "AVAX": ("avalanche-2", "Avalanche"),
    "LINK": ("chainlink", "Chainlink"), "MATIC": ("matic-network", "Polygon"),
    "SHIB": ("shiba-inu", "Shiba Inu"), "BCH": ("bitcoin-cash", "Bitcoin Cash"),
}
METALS = {"GOLD": "Золото", "SILVER": "Серебро"}

data = {"cache": {}, "cbr": {}, "portfolio": {}, "alerts": {},
        "favs": {}, "ahist": {}, "premium": {},
        "stats": {"users": {}, "alerts_set": 0, "alerts_hit": 0}}

def save():
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)

try:
    with open(DATA_FILE, encoding="utf-8") as f:
        data = json.load(f)
    for k in ("cache", "cbr", "portfolio", "alerts", "favs", "ahist", "premium"):
        data.setdefault(k, {})
    data.setdefault("stats", {"users": {}, "alerts_set": 0, "alerts_hit": 0})
except Exception:
    save()

def http(url, timeout=10):
    try:
        r = requests.get(url, timeout=timeout)
        if r.status_code == 200:
            return r
    except Exception:
        pass
    return None

# ---------------- ДАННЫЕ ----------------

def get_currencies():
    now = time.time()
    if now - data["cache"].get("cbr_t", 0) < 600 and data["cache"].get("cbr"):
        return data["cache"]["cbr"]
    r = http("https://www.cbr-xml-daily.ru/daily_json.js")
    if not r:
        return data["cache"].get("cbr", {})
    out = {}
    for code, v in r.json()["Valute"].items():
        out[code] = {"name": v["Name"], "rate": v["Value"] / v["Nominal"],
                     "prev": v["Previous"] / v["Nominal"]}
    data["cache"]["cbr"] = out
    data["cache"]["cbr_t"] = now
    save()
    return out

def get_crypto():
    now = time.time()
    if now - data["cache"].get("cg_t", 0) < 120 and data["cache"].get("cg"):
        return data["cache"]["cg"]
    ids = ",".join(x[0] for x in CRYPTOS.values())
    r = http("https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&ids=" + ids +
             "&price_change_percentage=24h,7d,30d")
    out = {}
    if r:
        for c in r.json():
            sym = c["symbol"].upper()
            if sym in CRYPTOS:
                out[sym] = {
                    "name": CRYPTOS[sym][1], "price": c["current_price"] or 0,
                    "cap": c["market_cap"] or 0, "vol": c["total_volume"] or 0,
                    "supply": c["circulating_supply"] or 0, "max_supply": c["max_supply"],
                    "ath": c["ath"] or 0, "ath_ch": c["ath_change_percentage"] or 0,
                    "rank": c["market_cap_rank"],
                    "ch24": c.get("price_change_percentage_24h") or 0,
                    "ch7": c.get("price_change_percentage_7d_in_currency") or 0,
                    "ch30": c.get("price_change_percentage_30d_in_currency") or 0,
                }
        data["cache"]["cg"] = out
        data["cache"]["cg_t"] = now
        save()
    return data["cache"].get("cg", out)
def metal_history(pair, days):
    r = http("https://stooq.com/q/d/l/?s=" + pair + "&i=d", timeout=15)
    if not r:
        return []
    out, since = [], datetime.utcnow() - timedelta(days=days)
    for line in r.text.strip().split("\n")[1:]:
        p = line.split(",")
        try:
            d = datetime.strptime(p[0], "%Y-%m-%d")
            if d >= since:
                out.append((d.strftime("%Y-%m-%d"), float(p[4])))
        except Exception:
            pass
    return out

def get_metals():
    now = time.time()
    if now - data["cache"].get("met_t", 0) < 600 and data["cache"].get("met"):
        return data["cache"]["met"]
    out = {}
    usd = get_currencies().get("USD", {}).get("rate", 90)
    for code, pair in (("GOLD", "xauusd"), ("SILVER", "xagusd")):
        h = metal_history(pair, 10)
        if len(h) >= 2:
            close, prev = h[-1][1], h[-2][1]
            out[code] = {"name": METALS[code], "ounce": close, "gram": close / GR,
                         "rub_gram": close / GR * usd, "ch24": (close - prev) / prev * 100}
    data["cache"]["met"] = out
    data["cache"]["met_t"] = now
    save()
    return out

def cbr_on(day):
    key = day.strftime("%Y-%m-%d")
    if key in data["cbr"]:
        return data["cbr"][key]
    url = ("https://www.cbr-xml-daily.ru/daily_json.js"
           if day.date() == datetime.utcnow().date()
           else "https://www.cbr-xml-daily.ru/archive/" + day.strftime("%Y/%m/%d") + "/daily_json.js")
    r = http(url)
    if not r:
        return None
    try:
        out = {c: x["Value"] / x["Nominal"] for c, x in r.json()["Valute"].items()}
        data["cbr"][key] = out
        if len(data["cbr"]) > 800:
            data["cbr"] = dict(list(data["cbr"].items())[-400:])
        save()
        return out
    except Exception:
        return None

# ---------------- АНАЛИЗ И ПРОГНОЗ ----------------

def history_prices(sym, days):
    sym = sym.upper()
    if sym in CRYPTOS:
        r = http("https://api.coingecko.com/api/v3/coins/" + CRYPTOS[sym][0] +
                 "/market_chart?vs_currency=usd&days=" + str(days))
        if r:
            return [p for _, p in r.json()["prices"]]
        return []
    if sym in METALS:
        return [c for _, c in metal_history("xauusd" if sym == "GOLD" else "xagusd", days + 10)]
    prices = []
    for k in range(days, -1, -1):
        rates = cbr_on(datetime.utcnow() - timedelta(days=k))
        if rates and sym in rates:
            prices.append(rates[sym])
    return prices

def analyze(sym):
    sym = sym.upper()
    prices = history_prices(sym, 30)
    if len(prices) < 15:
        return None
    gains = losses = 0.0
    for i in range(1, len(prices)):
        d = prices[i] - prices[i - 1]
        gains += max(d, 0)
        losses += max(-d, 0)
    rsi = 100 - 100 / (1 + gains / (losses or 1e-9))
    ch7 = (prices[-1] - prices[-8]) / prices[-8] * 100 if len(prices) > 7 else 0
    ch30 = (prices[-1] - prices[0]) / prices[0] * 100
    lo, hi = min(prices), max(prices)
    pos = (prices[-1] - lo) / (hi - lo + 1e-9) * 100
    score, reasons = 0, []
    if rsi < 35:
        score += 12
        reasons.append("актив перепродан (RSI %d) — исторически зона отскока" % round(rsi))
    elif rsi > 70:
        score -= 12
        reasons.append("актив перекуплен (RSI %d) — высок риск коррекции" % round(rsi))
    if ch7 > 2:
        score += 8
        reasons.append("растёт за неделю (+%.1f%%) — импульс вверх" % ch7)
    elif ch7 < -5:
        score -= 6
        reasons.append("просел за неделю (%.1f%%) — давление вниз" % ch7)
    if pos < 30:
        score += 10
        reasons.append("цена у нижней границы 30-дневного диапазона")
    elif pos > 75:
        score -= 8
        reasons.append("цена у верхней границы 30-дневного диапазона")
    if ch30 > 0:
        score += 5
        reasons.append("месячный тренд положительный")
    else:
        score -= 5
        reasons.append("месячный тренд отрицательный")
    prob = max(20, min(80, 50 + score))
    verdict = "перспективно" if prob >= 60 else ("осторожно" if prob >= 45 else "рискованно")
    return {"prob": round(prob), "verdict": verdict, "reasons": reasons,
            "rsi": round(rsi), "ch7": round(ch7, 1), "ch30": round(ch30, 1),
            "disclaimer": "Оценка по индикаторам, не гарантия. Рынок может пойти против любого сигнала."}

def forecast(sym, horizon=7):
    sym = sym.upper()
    prices = history_prices(sym, 90)
    if len(prices) < 40:
        return None
    rets = [(prices[i] - prices[i - 1]) / prices[i - 1] for i in range(1, len(prices))]
    mu = sum(rets) / len(rets)
    sigma = (sum((r - mu) ** 2 for r in rets) / len(rets)) ** 0.5
    price = prices[-1]
    expected = price * (1 + mu) ** horizon
    spread = 1.645 * sigma * price * (horizon ** 0.5)
    z = mu * (horizon ** 0.5) / (sigma or 1e-9)
    prob = max(15, min(85, NormalDist().cdf(z) * 100))
    verdict = ("шансы в плюс" if prob >= 60 else
               "примерно 50/50" if prob >= 45 else "шансы скорее в минус")
    return {"prob": round(prob), "verdict": verdict,
            "expected": round(expected, 6),
            "low": round(max(expected - spread, 0), 6),
            "high": round(expected + spread, 6),
            "disclaimer": "Прогноз по статистике за 90 дней, не гарантия. "
                          "Рынок может пойти против любого расчёта."}

def signals():
    """Топ сигналов по всем монетам — на основе данных, которые уже есть в кэше."""
    crypto = get_crypto()
    rows = []
    for sym, c in crypto.items():
        score = 0
        if c["ch7"] > 2: score += 2
        elif c["ch7"] < -5: score -= 1
        if c["ch30"] > 0: score += 1
        else: score -= 1
        if c["ath_ch"] > -15: score += 1  # близко к максимуму — сильный тренд
        rows.append({"sym": sym, "name": c["name"], "score": score,
                     "prob": max(20, min(75, 50 + score * 8)),
                     "ch7": round(c["ch7"], 1), "ch30": round(c["ch30"], 1)})
    rows.sort(key=lambda r: -r["prob"])
    return rows[:5]

# ---------------- СПРАВОЧНОЕ ----------------

def is_premium(uid):
    return data["premium"].get(str(uid), 0) > time.time()

def premium_left(uid):
    t = data["premium"].get(str(uid), 0) - time.time()
    return max(0, int(t // 86400)) if t > 0 else 0

def price_of(sym):
    sym = sym.upper()
    crypto, metals, cur = get_crypto(), get_metals(), get_currencies()
    if sym in crypto:
        return crypto[sym]["price"]
    if sym in metals:
        return metals[sym]["ounce"]
    if sym in cur:
        return cur[sym]["rate"]
    return None

def name_of(sym):
    sym = sym.upper()
    if sym in CRYPTOS:
        return CRYPTOS[sym][1]
    if sym in METALS:
        return METALS[sym]
    if sym in get_currencies():
        return get_currencies()[sym]["name"]
    return sym

def fmt(n):
    if n is None:
        return "—"
    if n >= 1e12:
        return "%.2f трлн $" % (n / 1e12)
    if n >= 1e9:
        return "%.2f млрд $" % (n / 1e9)
    if n >= 1e6:
        return "%.2f млн $" % (n / 1e6)
    if n >= 1000:
        return "{:,.0f}".format(n).replace(",", " ")
    return "{:,.2f}".format(n).replace(",", " ").replace(".", ",")

# ---------------- ПРЕМИУМ ----------------

PREMIUM_TEXT = ("⭐ <b>Премиум — 25 звёзд на 30 дней</b>\n\n"
                "Что входит:\n"
                "1️⃣ /forecast30 BTC — прогноз на <b>30 дней</b> с ценовым коридором\n"
                "2️⃣ /signals — топ-5 монет с лучшими шансами прямо сейчас\n"
                "3️⃣ Прогноз на 30 дней в мини-приложении (кнопка в карточке)\n"
                "4️⃣ Значок ⭐ PRO в приложении\n"
                "5️⃣ Приоритетная поддержка\n\n"
                "Бесплатно остаются: курсы, графики, анализ на 7 дней, "
                "портфель и алерты.")
def send_invoice(chat_id):
    try:
        requests.post(TG + "/sendInvoice", json={
            "chat_id": chat_id,
            "title": "Премиум на 30 дней",
            "description": "Прогноз на 30 дней, сигналы, PRO в приложении",
            "payload": "premium30",
            "currency": "XTR",
            "prices": [{"label": "Премиум", "amount": PREMIUM_PRICE}],
            "reply_markup": {"inline_keyboard": [[
                {"text": "Оплатить %d ⭐" % PREMIUM_PRICE, "pay": True}
            ]]}
        }, timeout=10)
    except Exception:
        pass

# ---------------- API ----------------

@app.route("/")
def home():
    return send_from_directory(os.path.dirname(os.path.abspath(file)), "index.html")

@app.route("/api/data")
def api_data():
    uid = request.args.get("uid")
    if uid:
        data["stats"]["users"][uid] = int(time.time())
        save()
    return jsonify({"currencies": get_currencies(), "crypto": get_crypto(),
                    "metals": get_metals(), "updated": int(time.time()),
                    "premium": is_premium(uid),
                    "premium_left": premium_left(uid) if uid else 0,
                    "stats": {"users": len(data["stats"]["users"]),
                              "alerts": sum(len(v) for v in data["alerts"].values()),
                              "hit": data["stats"].get("alerts_hit", 0)}})

@app.route("/api/news")
def api_news():
    crypto = get_crypto()
    items = sorted(crypto.items(), key=lambda kv: kv[1]["ch24"])
    gain = ["🟢 %s +%s%%" % (v["name"], round(v["ch24"], 1)) for _, v in items[-3:][::-1]]
    lose = ["🔴 %s %s%%" % (v["name"], round(v["ch24"], 1)) for _, v in items[:3]]
    met, cur = get_metals(), get_currencies()
    extra = []
    if "GOLD" in met:
        extra.append("🥇 Золото %s/унция (%+.1f%%)" % (fmt(met["GOLD"]["ounce"]), met["GOLD"]["ch24"]))
    if "SILVER" in met:
        extra.append("🥈 Серебро %s/унция (%+.1f%%)" % (fmt(met["SILVER"]["ounce"]), met["SILVER"]["ch24"]))
    if "USD" in cur:
        c = cur["USD"]
        extra.append("💵 Доллар %.2f ₽ (%+.2f%%)" % (c["rate"], (c["rate"] - c["prev"]) / c["prev"] * 100))
    return jsonify({"items": gain + lose + extra})

@app.route("/api/chart")
def api_chart():
    days = request.args.get("days", "30")
    symbols = request.args.get("symbols", "") or request.args.get("symbol", "")
    symbols = symbols.upper()
    out = {}
    for sym in [s for s in symbols.split(",") if s][:4]:
        if sym in CRYPTOS:
            r = http("https://api.coingecko.com/api/v3/coins/" + CRYPTOS[sym][0] +
                     "/market_chart?vs_currency=usd&days=" + str({"1": 1, "7": 7, "30": 30, "365": 365}.get(days, 30)))
            if r:
                out[sym] = [[t // 1000, round(p, 6)] for t, p in r.json()["prices"]]
        elif sym in METALS:
            n = {"1": 10, "7": 10, "30": 30, "365": 365}.get(days, 30)
            h = metal_history("xauusd" if sym == "GOLD" else "xagusd", n)
            out[sym] = [[int(datetime.strptime(d, "%Y-%m-%d").timestamp()), c] for d, c in h]
        elif sym in get_currencies():
            n = {"1": 2, "7": 8, "30": 30, "365": 365}.get(days, 30)
            stepn = max(1, n // 30)
            pts = []
            for k in range(0, n, stepn):
                rates = cbr_on(datetime.utcnow() - timedelta(days=k))
                if rates and sym in rates:
                    pts.append([int((datetime.utcnow() - timedelta(days=k)).timestamp()),
                                round(rates[sym], 4)])
            pts.sort()
            out[sym] = pts
    return jsonify({"series": out})

@app.route("/api/analyze/<sym>")
def api_analyze(sym):
    a = analyze(sym)
    return (jsonify(a), 200) if a else (jsonify({"error": "нет данных"}), 404)

@app.route("/api/forecast/<sym>")
def api_forecast(sym):
    uid = request.args.get("uid")
    horizon = 30 if request.args.get("days") == "30" else 7
    if horizon == 30 and not is_premium(uid):
        return jsonify({"error": "premium", "text": "Прогноз на 30 дней — премиум-функция. Оформи за 25 ⭐: /premium"}), 403
    f = forecast(sym, horizon)
    return (jsonify(f), 200) if f else (jsonify({"error": "нет данных"}), 404)

@app.route("/api/signals")
def api_signals():
    if not is_premium(request.args.get("uid")):
        return jsonify({"error": "premium", "text": "Сигналы — премиум-функция. Оформи за 25 ⭐: /premium"}), 403
    return jsonify({"items": signals()})

@app.route("/api/fav", methods=["GET", "POST", "DELETE"])
def api_fav():
    uid = request.args.get("uid", "0")
    favs = data["favs"].setdefault(uid, [])
    if request.method == "POST":
        j = request.get_json(silent=True) or {}
        sym = (j.get("asset") or "").upper()
        if sym and sym not in favs:
            favs.append(sym)
            save()
        return jsonify({"ok": True, "favs": favs})
    if request.method == "DELETE":
        sym = request.args.get("asset", "").upper()
        data["favs"][uid] = [s for s in favs if s != sym]
        save()
        return jsonify({"ok": True, "favs": data["favs"][uid]})
    return jsonify({"favs": favs})

@app.route("/api/port", methods=["GET", "POST", "DELETE"])
def api_port():
    uid = request.args.get("uid", "0")
    book = data["portfolio"].setdefault(uid, {})
    if request.method == "POST":
        j = request.get_json(silent=True) or {}
        sym = (j.get("asset") or "").upper()
        try:
            amt = float(j.get("amount", 0))
        except Exception:
            amt = 0
        if sym and amt > 0:
            book[sym] = book.get(sym, 0) + amt
            save()
        return jsonify({"ok": True})
    if request.method == "DELETE":
        sym = request.args.get("asset", "").upper()
        book.pop(sym, None)
        save()
        return jsonify({"ok": True})
    crypto, metals, cur = get_crypto(), get_metals(), get_currencies()
    usd_rate = cur.get("USD", {}).get("rate", 90)
    items, tot_usd = [], 0.0
    for sym, amt in book.items():
        if sym in crypto:
            usd = crypto[sym]["price"] * amt
            ch7 = crypto[sym]["ch7"]
            nm = crypto[sym]["name"]
        elif sym in metals:
            usd = metals[sym]["ounce"] * amt
            ch7 = metals[sym].get("ch24", 0)
            nm = metals[sym]["name"]
        elif sym in cur:
            usd = amt * cur[sym]["rate"] / usd_rate
            nm = cur[sym]["name"]
            h = cbr_on(datetime.utcnow() - timedelta(days=7))
            base = h.get(sym, cur[sym]["rate"]) if h else cur[sym]["rate"]
            ch7 = ((cur[sym]["rate"] - base) / (base or 1)) * 100 if h else 0
        else:
            continue
        tot_usd += usd
        items.append({"asset": sym, "name": nm, "amount": amt, "usd": round(usd, 2),
                      "rub": round(usd * usd_rate, 0), "ch7": round(ch7, 1)})
    for it in items:
        it["share"] = round(it["usd"] / tot_usd * 100, 1) if tot_usd else 0
    return jsonify({"items": items, "total_usd": round(tot_usd, 2),
                    "total_rub": round(tot_usd * usd_rate, 0)})

@app.route("/api/port/export")
def api_port_export():
    uid = request.args.get("uid", "0")
    book = data["portfolio"].get(uid, {})
    crypto, metals, cur = get_crypto(), get_metals(), get_currencies()
    usd_rate = cur.get("USD", {}).get("rate", 90)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Актив", "Название", "Количество", "Стоимость $", "Стоимость ₽"])
    for sym, amt in book.items():
        if sym in crypto:
            usd, nm = crypto[sym]["price"] * amt, crypto[sym]["name"]
        elif sym in metals:
            usd, nm = metals[sym]["ounce"] * amt, metals[sym]["name"]
        elif sym in cur:
            usd, nm = amt * cur[sym]["rate"] / usd_rate, cur[sym]["name"]
        else:
            continue
        w.writerow([sym, nm, amt, round(usd, 2), round(usd * usd_rate, 0)])
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=portfolio.csv"})

@app.route("/api/alert", methods=["GET", "POST", "DELETE"])
def api_alert():
    uid = request.args.get("uid", "0")
    book = data["alerts"].setdefault(uid, [])
    hist = data["ahist"].setdefault(uid, [])
    if request.method == "POST":
        j = request.get_json(silent=True) or {}
        try:
            price = float(j.get("price", 0))
        except Exception:
            price = 0
        if j.get("asset") and price > 0:
            book.append({"asset": j["asset"].upper(), "price": price, "dir": j.get("dir", "above")})
            data["stats"]["alerts_set"] = data["stats"].get("alerts_set", 0) + 1
            save()
        return jsonify({"ok": True})
    if request.method == "DELETE":
        sym = request.args.get("asset", "").upper()
        price = float(request.args.get("price", 0))
        data["alerts"][uid] = [a for a in book
                               if not (a["asset"] == sym and abs(a["price"] - price) < 1e-9)]
        save()
        return jsonify({"ok": True})
    return jsonify({"alerts": book, "history": hist[-20:][::-1]})

# ---------------- ФОНОВЫЕ ПРОЦЕССЫ ----------------

def alert_loop():
    while True:
        time.sleep(600)
        try:
            for uid, alerts in list(data["alerts"].items()):
                keep = []
                for a in alerts:
                    p = price_of(a["asset"])
                    hit = p and ((a["dir"] == "above" and p >= a["price"]) or
                                 (a["dir"] == "below" and p <= a["price"]))
                    if hit:
                        send_message(uid, "🔔 Алерт сработал!\n%s: %s %s %s" % (
                            name_of(a["asset"]), fmt(p),
                            "выше" if a["dir"] == "above" else "ниже", fmt(a["price"])))
                        data["ahist"].setdefault(uid, []).append({
                            "asset": a["asset"], "price": a["price"], "dir": a["dir"],
                            "hit_price": p, "at": int(time.time())})
                        data["stats"]["alerts_hit"] = data["stats"].get("alerts_hit", 0) + 1
                    else:
                        keep.append(a)
                data["alerts"][uid] = keep
            save()
        except Exception as e:
            print("alert error:", e)

def send_message(chat_id, text, markup=None):
    try:
        requests.post(TG + "/sendMessage",
                      json={"chat_id": chat_id, "text": text,
                            "parse_mode": "HTML", "reply_markup": markup}, timeout=10)
    except Exception:
        pass

def kb_start():
    return {"inline_keyboard": [
        [{"text": "📈 Открыть приложение", "web_app": {"url": WEBAPP_URL}}],
        [{"text": "⭐ Премиум за 25 звёзд", "callback_data": "premium"}]
    ]}

HELP = ("📊 <b>Курс Валют Pro</b>\n\n"
        "/rate USD — курс валюты\n"
        "/convert 100 USD — конвертация\n"
        "/analyze BTC — анализ монеты\n"
        "/forecast BTC — прогноз на 7 дней\n"
        "/premium — ⭐ премиум за 25 звёзд\n"
        "/myplan — статус подписки\n\n"
        "<b>Для премиум-подписчиков:</b>\n"
        "/forecast30 BTC — прогноз на 30 дней\n"
        "/signals — топ-5 монет с лучшими шансами\n"
        "/fav BTC — избранное\n"
        "/port — портфель\n"
        "/stat — статистика бота")

def handle(msg):
    chat = msg["chat"]["id"]
    uid = str(chat)
    text = (msg.get("text") or "").strip()
    sp = msg.get("successful_payment")
    if sp and sp.get("invoice_payload") == "premium30":
        until = max(data["premium"].get(uid, 0), time.time()) + PREMIUM_DAYS * 86400
        data["premium"][uid] = until
        save()
        send_message(chat, "⭐ <b>Премиум активирован!</b>\n\n"
                           "Теперь доступны:\n/forecast30 BTC — прогноз на месяц\n"
                           "/signals — топ монет\n"
                           "Прогноз на 30 дней в приложении.\n\n"
                           "Подписка до: %s" %
                     datetime.fromtimestamp(data["premium"][uid]).strftime("%d.%m.%Y"))
        return

    if text.startswith("/start"):
        send_message(chat, "Привет! Я показываю курсы валют, крипты и металлов.\n\n"
                           "Нажми кнопку ниже — откроется приложение с графиками, "
                           "портфелем и анализом рынка 👇\n\n"
                           "⭐ Есть и премиум: прогноз на 30 дней и сигналы. "
                           "Напиши /premium, чтобы узнать больше.", kb_start())
    elif text.startswith("/premium"):
        send_message(chat, PREMIUM_TEXT)
        send_invoice(chat)
    elif text.startswith("/myplan"):
        if is_premium(uid):
            until = datetime.fromtimestamp(data["premium"][uid]).strftime("%d.%m.%Y")
            send_message(chat, "⭐ Твой статус: <b>PRO</b>\nПодписка до %s" % until, kb_start())
        else:
            send_message(chat, "У тебя бесплатный тариф.\nПремиум — 25 ⭐ на 30 дней: /premium", kb_start())
    elif text.startswith("/signals"):
        if not is_premium(uid):
            send_message(chat, "🔐 /signals — премиум-функция.\nОформи за %d ⭐: /premium" % PREMIUM_PRICE, kb_start())
            return
        rows = signals()
        body = "🎯 <b>Топ-5 сигналов сейчас</b>\n\n" + "\n".join(
            "%s %s — шанс ~%d%% (7д %+.1f%%, 30д %+.1f%%)" % (
                "🟢" if r["score"] > 0 else "⚪", r["name"], r["prob"], r["ch7"], r["ch30"])
            for r in rows) + "\n\n<i>Оценка по индикаторам, не гарантия.</i>"
        send_message(chat, body, kb_start())
    elif text.startswith("/forecast30"):
        parts = text.split()
        if not is_premium(uid):
            send_message(chat, "🔐 /forecast30 — премиум-функция.\nОформи за %d ⭐: /premium" % PREMIUM_PRICE, kb_start())
            return
        if len(parts) < 2:
            send_message(chat, "Укажи актив: /forecast30 BTC", kb_start())
            return
        f = forecast(parts[1].upper(), 30)
        if not f:
            send_message(chat, "Не нашёл такой актив. Пример: /forecast30 BTC", kb_start())
            return
        body = ("🔮 <b>Прогноз %s на 30 дней</b>\n\n" % name_of(parts[1].upper()) +
                "Вероятность роста: ~%d%% — %s\n"
                "Ожидаемая цена: %s\n"
                "Коридор (90%% случаев): %s — %s\n\n<i>%s</i>" % (
                    f["prob"], f["verdict"], fmt(f["expected"]),
                    fmt(f["low"]), fmt(f["high"]), f["disclaimer"]))
        send_message(chat, body, kb_start())
    elif text.startswith("/forecast"):
        parts = text.split()
        if len(parts) < 2:
            send_message(chat, "Укажи актив: /forecast BTC", kb_start())
            return
        f = forecast(parts[1].upper(), 7)
        if not f:
            send_message(chat, "Не нашёл такой актив. Пример: /forecast BTC", kb_start())
            return
        body = ("🔮 <b>Прогноз %s на 7 дней</b>\n\n" % name_of(parts[1].upper()) +
                "Вероятность роста: ~%d%% — %s\n"
                "Ожидаемая цена: %s\n"
                "Коридор (90%% случаев): %s — %s\n\n<i>%s</i>" % (
                    f["prob"], f["verdict"], fmt(f["expected"]),
                    fmt(f["low"]), fmt(f["high"]), f["disclaimer"]))
        send_message(chat, body, kb_start())
    elif text.startswith("/analyze"):
        parts = text.split()
        if len(parts) < 2:
            send_message(chat, "Укажи актив: /analyze BTC", kb_start())
            return
        a = analyze(parts[1].upper())
        if not a:
            send_message(chat, "Не нашёл такой актив. Пример: /analyze BTC", kb_start())
            return
        body = ("🤖 <b>Анализ %s</b>\n\n" % name_of(parts[1].upper()) +
                "\n".join("• " + r for r in a["reasons"]) +
                "\n\nВероятность роста: ~%d%% — <b>%s</b>\n"
                "RSI: %s | 7д: %+.1f%% | 30д: %+.1f%%\n\n<i>%s</i>" % (
                    a["prob"], a["verdict"], a["rsi"], a["ch7"], a["ch30"], a["disclaimer"]))
        send_message(chat, body, kb_start())
    elif text.startswith("/fav"):
        parts = text.split()
        if len(parts) < 2:
            send_message(chat, "Укажи актив: /fav BTC", kb_start())
            return
        sym = parts[1].upper()
        favs = data["favs"].setdefault(uid, [])
        if sym in favs:
            favs.remove(sym)
            send_message(chat, "Убрал %s из избранного." % sym, kb_start())
        else:
            favs.append(sym)
            send_message(chat, "⭐ Добавил %s в избранное." % sym, kb_start())
        save()
    elif text.startswith("/port"):
        book = data["portfolio"].get(uid, {})
        if not book:
            send_message(chat, "Портфель пуст. Добавь активы в приложении 👇", kb_start())
            return
        crypto, metals, cur = get_crypto(), get_metals(), get_currencies()
        usd_rate = cur.get("USD", {}).get("rate", 90)
        total, lines = 0.0, []
        for sym, amt in book.items():
            if sym in crypto:
                usd = crypto[sym]["price"] * amt
            elif sym in metals:
                usd = metals[sym]["ounce"] * amt
            elif sym in cur:
                usd = amt * cur[sym]["rate"] / usd_rate
            else:
                continue
            total += usd
            lines.append("%s: %s = %s $" % (name_of(sym), amt, fmt(usd)))
        send_message(chat, "👛 <b>Портфель</b>\n\n" + "\n".join(lines) +
                     "\n\nИтого: %s $ (%s ₽)" % (fmt(total), fmt(total * usd_rate)), kb_start())
    elif text.startswith("/rate"):
        parts = text.split()
        if len(parts) < 2:
            send_message(chat, "Укажи валюту: /rate USD", kb_start())
            return
        sym = parts[1].upper()
        cur = get_currencies()
        if sym in cur:
            c = cur[sym]
            send_message(chat, "%s: %.2f ₽ (%+.2f%% за день)" % (
                c["name"], c["rate"], (c["rate"] - c["prev"]) / c["prev"] * 100), kb_start())
        else:
            p = price_of(sym)
            if p:
                send_message(chat, "%s: %s $" % (name_of(sym), fmt(p)), kb_start())
            else:
                send_message(chat, "Не нашёл такую валюту.", kb_start())
    elif text.startswith("/convert"):
        parts = text.split()
        if len(parts) == 3:
            try:
                amt = float(parts[1].replace(",", "."))
                sym = parts[2].upper()
                cur = get_currencies()
                if sym in cur:
                    send_message(chat, "%s %s = %s ₽" % (fmt(amt), sym, fmt(amt * cur[sym]["rate"])), kb_start())
                    return
            except Exception:
                pass
        send_message(chat, "Пример: /convert 100 USD", kb_start())
    else:
        send_message(chat, "Напиши /help — покажу, что я умею 🙂", kb_start())

def bot_loop():
    offset = 0
    while True:
        try:
            r = http(TG + "/getUpdates?timeout=30&offset=" + str(offset), timeout=40)
            if r:
                for u in r.json().get("result", []):
                    offset = u["update_id"] + 1
                    if u.get("pre_checkout_query"):
                        requests.post(TG + "/answerPreCheckoutQuery",
                                      json={"pre_checkout_query_id": u["pre_checkout_query"]["id"],
                                            "ok": True}, timeout=10)
                    if u.get("message"):
                        handle(u["message"])
        except Exception:
            time.sleep(3)

if __name__ == "__main__":
    threading.Thread(target=bot_loop, daemon=True).start()
    threading.Thread(target=alert_loop, daemon=True).start()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))