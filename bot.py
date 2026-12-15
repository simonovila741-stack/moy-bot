import asyncio
import json
import os
import re
import time
from datetime import date, datetime, timedelta, timezone

import aiohttp
from aiohttp import web

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandObject
from aiogram.types import (Message, PreCheckoutQuery, LabeledPrice,
                           InlineKeyboardMarkup, InlineKeyboardButton,
                           MenuButtonWebApp, WebAppInfo)

BOT_TOKEN = os.getenv("BOT_TOKEN", "8858671545:AAGemZYQ11wenr_b2K-jt9E3-bMbI5ZBVcw")
WEBAPP_URL = os.getenv("WEBAPP_URL", "")
PORT = int(os.getenv("PORT", "8080"))
PREMIUM_PRICE = 25
FREE_ALERT_LIMIT = 3

MSK = timezone(timedelta(hours=3))

bot = Bot(BOT_TOKEN)
dp = Dispatcher()

alerts = {}
premium = set()
favorites = {}    # uid -> список избранных кодов
subscribers = {}  # uid -> True (подписка на дайджест)
portfolio = {}    # uid -> {код: количество}

# Сырьё и крипта: тикер Yahoo -> название и единица
MARKET = [
    ("BZ=F", "Нефть Brent", "за баррель"),
    ("CL=F", "Нефть WTI", "за баррель"),
    ("GC=F", "Золото (биржа)", "за унцию"),
    ("SI=F", "Серебро", "за унцию"),
    ("HG=F", "Медь", "за фунт"),
    ("NG=F", "Природный газ", "за MMBtu"),
    ("BTC-USD", "Биткоин", "за монету"),
    ("ETH-USD", "Эфириум", "за монету"),
    ("TON-USD", "TON", "за монету"),
]
METALS = [("XAU", "Золото"), ("XAG", "Серебро"),
          ("XPT", "Платина"), ("XPD", "Палладий")]
POPULAR = ["USD", "EUR", "CNY", "GBP", "KZT", "AED", "TRY", "JPY"]

# Русские слова -> коды
CURRENCY_WORDS = {
    "доллар": "USD", "доллара": "USD", "долларов": "USD",
    "евро": "EUR",
    "рубль": "RUB", "рубля": "RUB", "рублей": "RUB", "руб": "RUB",
    "юань": "CNY", "юаня": "CNY", "юаней": "CNY",
    "фунт": "GBP", "фунтов": "GBP",
    "иена": "JPY", "иен": "JPY",
    "лира": "TRY", "лир": "TRY",
    "тенге": "KZT",
    "дирхам": "AED", "дирхамов": "AED",
    "гривна": "UAH", "гривны": "UAH", "гривен": "UAH",
    "франк": "CHF", "франков": "CHF",
    "золото": "XAU", "серебро": "XAG", "платина": "XPT",
    "биткоин": "BTC-USD", "биткоина": "BTC-USD", "btc": "BTC-USD",
    "эфириум": "ETH-USD", "эфира": "ETH-USD", "eth": "ETH-USD",
    "тонкоин": "TON-USD", "ton": "TON-USD",
}

rates_cache = {"day": None, "data": None}
market_cache = {"time": 0, "data": {}}
history_cache = {}


# ---------- Курсы валют и металлов (ЦБ РФ) ----------

async def get_rates() -> dict:
    today = date.today()
    if rates_cache["day"] == today:
        return rates_cache["data"]
    async with aiohttp.ClientSession() as s:
        async with s.get("https://www.cbr-xml-daily.ru/daily_json.js") as r:
            data = await r.json(content_type=None)
    rates = {"RUB": 1.0}
    for code, v in data["Valute"].items():
        rates[code] = round(v["Value"] / v["Nominal"], 4)
        rates["prev_" + code] = round(v["Previous"] / v["Nominal"], 4)
    rates_cache.update(day=today, data=rates)
    return rates


# ---------- Сырьё и крипта (Yahoo Finance) ----------

async def get_market() -> dict:
    now = time.time()
    if market_cache["data"] and now - market_cache["time"] < 600:
        return market_cache["data"]
    out = {}
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    async with aiohttp.ClientSession(headers=headers) as s:
        for symbol, name, unit in MARKET:
            url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
                   + symbol.replace("=", "%3D") + "?range=5d&interval=1d")
            try:
                async with s.get(url) as r:
                    data = await r.json()
                res = data["chart"]["result"][0]
                price = res["meta"]["regularMarketPrice"]
                prev = res["meta"]["chartPreviousClose"]
                out[symbol] = {"name": name, "unit": unit,
                               "price": round(price, 2), "prev": round(prev, 2)}
            except Exception:
                pass
    if out:
        market_cache.update(time=now, data=out)
    return out


# ---------- История для графиков (30 дней) ----------
async def get_history(code: str) -> list:
    today = date.today()
    if code in history_cache and history_cache[code][0] == today:
        return history_cache[code][1]
    out = []
    if code in await get_rates():
        d = today - timedelta(days=31)
        async with aiohttp.ClientSession() as s:
            while d < today:
                try:
                    async with s.get(
                        f"https://www.cbr-xml-daily.ru/archive/{d:%Y/%m/%d}/daily_json.js"
                    ) as r:
                        if r.status == 200:
                            data = await r.json(content_type=None)
                            v = data.get("Valute", {}).get(code)
                            if v:
                                out.append({"date": d.isoformat(),
                                            "value": round(v["Value"] / v["Nominal"], 4)})
                except Exception:
                    pass
                d += timedelta(days=1)
    else:
        url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
               + code.replace("=", "%3D") + "?range=1mo&interval=1d")
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
        try:
            async with aiohttp.ClientSession(headers=headers) as s:
                async with s.get(url) as r:
                    data = await r.json()
            res = data["chart"]["result"][0]
            ts = res.get("timestamp") or []
            closes = res["indicators"]["quote"][0].get("close") or []
            for t, c in zip(ts, closes):
                if c:
                    out.append({"date": time.strftime("%Y-%m-%d", time.gmtime(t)),
                                "value": round(c, 4)})
        except Exception:
            pass
    if len(out) >= 3:
        history_cache[code] = (today, out)
    return out


# ---------- Помощники ----------

def fmt(n) -> str:
    try:
        return f"{n:,.2f}".replace(",", " ")
    except (TypeError, ValueError):
        return str(n)


def delta_line(price, prev):
    if not prev:
        return "➖", 0.0
    diff = (price - prev) / prev * 100
    return ("📈" if diff > 0 else ("📉" if diff < 0 else "➖")), diff


async def get_any_price(code: str):
    """(цена, предыдущая, единица) или None."""
    rates = await get_rates()
    if code in rates:
        return rates[code], rates.get("prev_" + code, rates[code]), "₽"
    market = await get_market()
    if code in market:
        m = market[code]
        return m["price"], m["prev"], "$"
    return None


def rub_price(code, rates, market):
    """Цена единицы кода в рублях."""
    if code == "RUB":
        return 1.0
    if code in rates:
        return rates[code]
    if code in market:
        return market[code]["price"] * rates["USD"]
    return None


def open_app_kb():
    if not WEBAPP_URL:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="📈 Открыть приложение",
                             web_app=WebAppInfo(url=WEBAPP_URL))
    ]])


def save_data():
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump({"alerts": alerts, "premium": list(premium),
                   "favorites": favorites, "subscribers": subscribers,
                   "portfolio": portfolio}, f, ensure_ascii=False)


try:
    with open("data.json", encoding="utf-8") as f:
        d = json.load(f)
        alerts = d.get("alerts", {})
        premium = set(d.get("premium", []))
        favorites = d.get("favorites", {})
        subscribers = d.get("subscribers", {})
        portfolio = d.get("portfolio", {})
except FileNotFoundError:
    pass


# ---------- Умный конвертер без команд ----------

def parse_free_text(text, known_codes):
    t = " " + text.lower().strip() + " "
    m = re.search(r"\d[\d\s]*[.,]?\d*", t)
    if not m:
        return None
    amount_s = m.group().replace(" ", "").replace(",", ".")
    try:
        amount = float(amount_s)
    except ValueError:
        return None
    zone = t[:m.start()] + " " + t[m.end():]
    codes = []
    for w in CURRENCY_WORDS:
        if re.search(r"\b" + re.escape(w) + r"\b", zone):
            c = CURRENCY_WORDS[w]
            if c not in codes:
                codes.append(c)
    for c in known_codes:
        if len(c) == 3 and c != "RUB" and re.search(r"\b" + c.lower() + r"\b", zone):
            if c not in codes:
                codes.append(c)
    if not codes:
        return None
    src = codes[0]
    dst = codes[1] if len(codes) > 1 else "RUB"
    if src == dst:
        return None
    return amount, src, dst
@dp.message(F.text & ~F.text.startswith("/"))
async def smart_convert(m: Message):
    text = m.text or ""


    rates = await get_rates()
    known = [c for c in rates if not c.startswith("prev_")]
    parsed = parse_free_text(text, known)
    if not parsed:
        return
    amount, src, dst = parsed
    market = await get_market()
    src_rub = rub_price(src, rates, market)
    dst_rub = rub_price(dst, rates, market)
    if src_rub is None or dst_rub is None:
        return
    result = amount * src_rub / dst_rub
    unit_src = "$" if (src in market and src not in rates) else "₽"
    unit_dst = "$" if (dst in market and dst not in rates) else "₽"
    arrow, diff = delta_line(src_rub, rates.get("prev_" + src, src_rub))
    await m.answer(
        f"{fmt(amount)} {src} = {fmt(result)} {dst}\n"
        f"Курс {src}: {fmt(src_rub)} {unit_src} {arrow} {diff:+.2f}%\n"
        "Источник: ЦБ РФ и биржевые котировки",
        reply_markup=open_app_kb())


# ---------- Команды бота ----------

@dp.message(Command("start"))
async def cmd_start(m: Message):
    await m.answer(
        "👋 Привет! Я — бот про деньги: валюты, золото, нефть, медь, газ и крипта.\n\n"

        "🧠 БОЛЬШИНСТВО ДЕЙСТВИЙ — ПРОСТО ТЕКСТОМ:\n"
        "• «100 долларов» — курс и сумма в рублях\n"
        "• «1000 рублей в юани» — конвертация\n"
        "• «0.5 биткоина» — посчитаю по биржевому курсу\n"
        "• «2 золота» — в рублях за грамм\n"
        "Никакие команды запоминать не обязательно!\n\n"

        "📊 ОСНОВНЫЕ КОМАНДЫ:\n"
        "/rate USD — курс валюты (без аргумента — твоё избранное)\n"
        "/raw — нефть, золото, медь, газ, крипта\n"
        "/top — что сильнее всего изменилось за день\n"
        "/convert 100 USD RUB — классический конвертер\n\n"

        "⚡ ЛИЧНЫЕ ИНСТРУМЕНТЫ:\n"
        "/fav USD EUR XAU — избранное (покажу только их в /rate)\n"
        "/subscribe — дайджест каждое утро в 9:00 по Москве\n"
        "/port 100 usd — твой портфель: добавь валюты и следи за суммой\n"
        "/alert EUR 90 ниже — уведомлю, когда цена дойдёт до отметки\n\n"

        "⭐ ПРЕМИУМ:\n"
        "/premium — безлимит алертов за звёзды\n\n"

        "❓ Можно просто спросить: «сколько в долларах 5000 рублей»\n"
        "Графики и красивый интерфейс — в приложении 👇",
        reply_markup=open_app_kb())


@dp.message(Command("rate"))
async def cmd_rate(m: Message, command: CommandObject):
    uid = str(m.from_user.id)
    codes = (command.args or "").upper().split() or favorites.get(uid, POPULAR)
    lines = []
    for code in codes:
        got = await get_any_price(code)
        if got is None:
            lines.append(f"— не знаю «{code}»")
            continue
        price, prev, unit = got
        arrow, diff = delta_line(price, prev)
        lines.append(f"{code}: {fmt(price)} {unit} {arrow} {diff:+.2f}%")
    await m.answer("📊 Курсы:\n\n" + "\n".join(lines) +
                   "\n\nИсточник: ЦБ РФ и биржевые котировки",
                   reply_markup=open_app_kb())
@dp.message(Command("raw"))
async def cmd_raw(m: Message):
    market = await get_market()
    if not market:
        await m.answer("Котировки не загрузились, попробуй позже.")
        return
    lines = []
    for symbol, name, unit in MARKET:
        md = market.get(symbol)
        if md:
            arrow, diff = delta_line(md["price"], md["prev"])
            lines.append(f"{name} — {fmt(md['price'])} {unit} {arrow} {diff:+.2f}%")
    rates = await get_rates()
    for code, name in METALS:
        if code in rates:
            arrow, diff = delta_line(rates[code], rates.get("prev_" + code, rates[code]))
            lines.append(f"{name} (ЦБ) — {fmt(rates[code])} ₽/г {arrow} {diff:+.2f}%")
    await m.answer("🌍 Рынок сейчас:\n\n" + "\n".join(lines),
                   reply_markup=open_app_kb())


@dp.message(Command("top"))
async def cmd_top(m: Message):
    rates = await get_rates()
    movers = []
    for code, v in rates.items():
        if code.startswith("prev_") or code == "RUB":
            continue
        prev = rates.get("prev_" + code)
        if prev:
            movers.append((code, (v - prev) / prev * 100))
    movers.sort(key=lambda x: abs(x[1]), reverse=True)
    lines = [f"{'📈' if d > 0 else '📉'} {c} {d:+.2f}% — {fmt(rates[c])} ₽"
             for c, d in movers[:5]]
    market = await get_market()
    for symbol, name, unit in MARKET:
        md = market.get(symbol)
        if md:
            arrow, diff = delta_line(md["price"], md["prev"])
            lines.append(f"{arrow} {name} {diff:+.2f}% — {fmt(md['price'])} {unit}")
    await m.answer("🔥 Движения дня:\n\n" + "\n".join(lines),
                   reply_markup=open_app_kb())


@dp.message(Command("convert"))
async def cmd_convert(m: Message, command: CommandObject):
    parts = (command.args or "").replace(",", ".").split()
    if len(parts) != 3 or not parts[0].replace(".", "").isdigit():
        await m.answer("Формат: /convert 100 USD RUB")
        return
    amount, src, dst = float(parts[0]), parts[1].upper(), parts[2].upper()
    rates = await get_rates()
    market = await get_market()
    src_rub, dst_rub = rub_price(src, rates, market), rub_price(dst, rates, market)
    if src_rub is None or dst_rub is None:
        await m.answer("Не знаю такую валюту. Попробуй: " + ", ".join(POPULAR))
        return
    result = amount * src_rub / dst_rub
    await m.answer(f"{fmt(amount)} {src} = {fmt(result)} {dst}",
                   reply_markup=open_app_kb())


@dp.message(Command("fav"))
async def cmd_fav(m: Message, command: CommandObject):
    uid = str(m.from_user.id)
    args = (command.args or "").upper().split()
    if not args:
        my = favorites.get(uid, [])
        await m.answer("⭐ Избранное: " + (", ".join(my) if my else "пусто") +
                       "\n\nНастроить: /fav USD EUR XAU\nУбрать всё: /fav off")
        return
    if args[0] == "OFF":
        favorites.pop(uid, None)
    else:
        favorites[uid] = args
    save_data()
    await m.answer("⭐ Сохранено! Теперь /rate показывает твои валюты.")


@dp.message(Command("subscribe"))
async def cmd_sub(m: Message):
    uid = str(m.from_user.id)
    if subscribers.get(uid):
        subscribers.pop(uid, None)
        save_data()
        await m.answer("Подписка на дайджест выключена.")
    else:
        subscribers[uid] = True
        save_data()
        await m.answer("✅ Подписка включена! Каждое утро в 9:00 по Москве — "
                       "курс твоих избранных валют.\nВыключить: /subscribe ещё раз.")


@dp.message(Command("port"))
async def cmd_port(m: Message, command: CommandObject):
    uid = str(m.from_user.id)
    args = (command.args or "").lower().split()
    rates = await get_rates()
    market = await get_market()
    known = [c for c in rates if not c.startswith("prev_")] + list(market.keys())
    if args:
        if len(args) != 2 or not args[0].lstrip("-").replace(".", "").isdigit():
            await m.answer("Формат: /port 100 usd\nУбрать: /port -50 usd")
            return
        amount = float(args[0].replace(",", "."))
        code = args[1].upper()
        match = [c for c in known if c == code or c.startswith(code + "-")]
        if not match:
            await m.answer(f"Не знаю «{code}».")
            return
        code = match[0]
        my = portfolio.setdefault(uid, {})
        my[code] = round(my.get(code, 0) + amount, 4)
        if my[code] == 0:
            my.pop(code, None)
        if not my:
            portfolio.pop(uid, None)
        save_data()
        await m.answer("💼 Портфель обновлён.")
        return
    my = portfolio.get(uid, {})
    if not my:
        await m.answer("Портфель пуст. Добавь: /port 100 usd")
        return
    lines, total, total_prev = [], 0.0, 0.0
    for code, qty in my.items():
        cur = rub_price(code, rates, market)
        if cur is None:
            continue
        prev = rates.get("prev_" + code, cur)
        if code in market:
            prev = market[code]["prev"] * rates["USD"]
        rub_now, rub_prev = cur * qty, prev * qty
        total += rub_now
        total_prev += rub_prev
        arrow, diff = delta_line(rub_now, rub_prev)
        lines.append(f"{code}: {fmt(qty)} → {fmt(rub_now)} ₽ {arrow} {diff:+.2f}%")
    if total_prev:
        arrow, diff = delta_line(total, total_prev)
        lines.append(f"\n💼 Итого: {fmt(total)} ₽ {arrow} {diff:+.2f}% за день")
    await m.answer("💼 Твой портфель:\n\n" + "\n".join(lines),
                   reply_markup=open_app_kb())


@dp.message(Command("alert"))
async def cmd_alert(m: Message, command: CommandObject):
    parts = (command.args or "").split()
    if len(parts) != 3 or not parts[1].replace(".", "").replace(",", "").isdigit():
        await m.answer("Формат: /alert EUR 90 ниже\nИли: /alert BTC-USD 95000 выше")
        return
    code = parts[0].upper()
    value = float(parts[1].replace(",", "."))
    direction = parts[2].lower()
    if direction not in ("ниже", "выше"):
        await m.answer("Направление: «ниже» или «выше»")
        return
    if await get_any_price(code) is None:
        await m.answer(f"Не знаю «{code}». Например: USD, XAU, BZ=F, BTC-USD")
        return
    uid = str(m.from_user.id)
    if uid not in premium and len(alerts.get(uid, [])) >= FREE_ALERT_LIMIT:
        await m.answer(f"Бесплатно — {FREE_ALERT_LIMIT} алерта. Без лимита — /premium ⭐")
        return
    alerts.setdefault(uid, []).append({"code": code, "value": value, "dir": direction})
    save_data()
    await m.answer(f"✅ Алерт создан: {code} {direction} {fmt(value)}")


@dp.message(Command("alerts"))
async def cmd_alerts(m: Message):
    mine = alerts.get(str(m.from_user.id), [])
    if not mine:
        await m.answer("Алертов нет. Создай: /alert EUR 90 ниже")
        return
    lines = [f"{i+1}. {a['code']} — {a['dir']} {fmt(a['value'])}"
             for i, a in enumerate(mine)]
    await m.answer("🔔 Твои алерты:\n" + "\n".join(lines) + "\n\nУдалить: /del номер")


@dp.message(Command("del"))
async def cmd_del(m: Message, command: CommandObject):
    uid = str(m.from_user.id)
    mine = alerts.get(uid, [])
    if not (command.args or "").isdigit() or not (0 <= int(command.args) - 1 < len(mine)):
        await m.answer("Формат: /del 1 (номер из /alerts)")
        return
    removed = mine.pop(int(command.args) - 1)
    if not mine:
        alerts.pop(uid, None)
    save_data()
    await m.answer(f"Удалён: {removed['code']} {removed['dir']} {fmt(removed['value'])}")


@dp.message(Command("premium"))
async def cmd_premium(m: Message):
    if m.from_user.id in premium:
        await m.answer("У тебя уже премиум ⭐ Спасибо!")
        return
    await m.answer_invoice(
        title="Премиум на месяц",
        description="Безлимит алертов и полная история курса",
        payload="premium_1m", currency="XTR",
        prices=[LabeledPrice(label="Премиум", amount=PREMIUM_PRICE)])
@dp.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    await q.answer(ok=True)


@dp.message(F.successful_payment)
async def paid(m: Message):
    premium.add(m.from_user.id)
    save_data()
    await m.answer("🎉 Премиум активирован! Теперь алертов — без лимита.")


# ---------- Фоновые циклы ----------

async def alert_loop():
    while True:
        try:
            rates = await get_rates()
            market = await get_market()
            for uid, user_alerts in list(alerts.items()):
                for a in list(user_alerts):
                    code = a["code"]
                    if code in rates:
                        cur = rates[code]
                    elif code in market:
                        cur = market[code]["price"]
                    else:
                        continue
                    hit = (a["dir"] == "ниже" and cur <= a["value"]) or \
                          (a["dir"] == "выше" and cur >= a["value"])
                    if hit:
                        try:
                            await bot.send_message(
                                int(uid),
                                f"🔔 Алерт! {code} сейчас {fmt(cur)} — "
                                f"{a['dir']} {fmt(a['value'])}",
                                reply_markup=open_app_kb())
                        except Exception:
                            pass
                        user_alerts.remove(a)
                if not user_alerts:
                    alerts.pop(uid, None)
            save_data()
        except Exception as e:
            print("Ошибка алертов:", e)
        await asyncio.sleep(600)


def digest_text(uid, rates, market):
    codes = favorites.get(uid, ["USD", "EUR"])
    lines = []
    for code in codes:
        if code in rates:
            prev = rates.get("prev_" + code, rates[code])
            arrow, diff = delta_line(rates[code], prev)
            lines.append(f"{code}: {fmt(rates[code])} ₽ {arrow} {diff:+.2f}%")
        elif code in market:
            md = market[code]
            arrow, diff = delta_line(md["price"], md["prev"])
            lines.append(f"{md['name']}: {fmt(md['price'])} {md['unit']} {arrow} {diff:+.2f}%")
    movers = []
    for code, v in rates.items():
        if code.startswith("prev_") or code == "RUB":
            continue
        prev = rates.get("prev_" + code)
        if prev:
            movers.append((code, (v - prev) / prev * 100))
    movers.sort(key=lambda x: abs(x[1]), reverse=True)
    if movers:
        lines.append("\n🔥 Больше всего изменились: " +
                     ", ".join(f"{c} {d:+.2f}%" for c, d in movers[:3]))
    return "☀️ Доброе утро! Твой дайджест:\n\n" + "\n".join(lines)


async def digest_loop():
    while True:
        try:
            now = datetime.now(MSK)
            target = now.replace(hour=9, minute=0, second=0, microsecond=0)
            if target <= now:
                target += timedelta(days=1)
            await asyncio.sleep((target - now).total_seconds())
            rates, market = await get_rates(), await get_market()
            for uid in list(subscribers.keys()):
                try:
                    await bot.send_message(int(uid), digest_text(uid, rates, market),
                                           reply_markup=open_app_kb())
                except Exception:
                    pass
        except Exception as e:
            print("Ошибка дайджеста:", e)
            await asyncio.sleep(300)


# ---------- Веб-сервер для мини-приложения ----------

async def api_rates(request):
    rates = await get_rates()
    return web.json_response({k: v for k, v in rates.items()
                              if not k.startswith("prev_")})


async def api_market(request):
    return web.json_response(await get_market())


async def api_history(request):
    code = request.match_info["code"].upper()
    return web.json_response(await get_history(code))


async def api_alerts(request):
    uid = request.rel_url.query.get("user_id", "")
    return web.json_response(alerts.get(uid, []))
async def api_add_alert(request):
    data = await request.json()
    uid, code = str(data.get("user_id", "")), str(data.get("code", "")).upper()
    value, direction = data.get("value"), data.get("dir", "ниже")
    if not uid or not code or value is None or direction not in ("ниже", "выше"):
        return web.json_response({"error": "bad request"}, status=400)
    if await get_any_price(code) is None:
        return web.json_response({"error": "unknown"}, status=400)
    if uid not in premium and len(alerts.get(uid, [])) >= FREE_ALERT_LIMIT:
        return web.json_response({"error": "limit"}, status=402)
    alerts.setdefault(uid, []).append(
        {"code": code, "value": float(value), "dir": direction})
    save_data()
    return web.json_response({"ok": True})


async def api_del_alert(request):
    data = await request.json()
    uid, idx = str(data.get("user_id", "")), int(data.get("index", -1))
    mine = alerts.get(uid, [])
    if 0 <= idx < len(mine):
        mine.pop(idx)
        if not mine:
            alerts.pop(uid, None)
        save_data()
    return web.json_response({"ok": True})


async def index(request):
    if os.path.exists("index.html"):
        return web.FileResponse("index.html")
    return web.Response(text="Приложение ещё не настроено")


async def main():
    if WEBAPP_URL:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(
                type="web_app", text="💱 Открыть",
                web_app=WebAppInfo(url=WEBAPP_URL)))
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/api/rates", api_rates)
    app.router.add_get("/api/market", api_market)
    app.router.add_get("/api/history/{code}", api_history)
    app.router.add_get("/api/alerts", api_alerts)
    app.router.add_post("/api/alert", api_add_alert)
    app.router.add_post("/api/alert/delete", api_del_alert)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()
    print("Сервер запущен на порту", PORT)
    asyncio.create_task(alert_loop())
    asyncio.create_task(digest_loop())
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())