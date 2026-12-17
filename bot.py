import os, time, json, math, threading, csv, io
import requests
from flask import Flask, Response, request

TOKEN = os.environ.get("BOT_TOKEN") or os.environ.get("TOKEN") or ""
TG = "https://api.telegram.org/bot" + TOKEN
WEBAPP_URL = os.environ.get("WEBAPP_URL", "https://moy-bot-sbet.onrender.com")

app = Flask("bot")

PREMIUM = {}
PORTFOLIO = {}
HIST = {}

CUR_CODES = ["USD", "EUR", "GBP", "CNY", "JPY", "CHF", "KZT", "TRY", "AED"]
CRYPTO = [
    ("bitcoin", "BTC", "Bitcoin"), ("ethereum", "ETH", "Ethereum"),
    ("the-open-network", "TON", "Toncoin"), ("solana", "SOL", "Solana"),
    ("ripple", "XRP", "XRP"), ("dogecoin", "DOGE", "Dogecoin"),
    ("binancecoin", "BNB", "BNB"), ("cardano", "ADA", "Cardano"),
    ("tron", "TRX", "TRON")
]
METALS = [("XAU", "Золото"), ("XAG", "Серебро"), ("XPT", "Платина")]
FALLBACK_METALS = {"XAU": 2700.0, "XAG": 30.0, "XPT": 950.0}

def is_premium(uid):
    return PREMIUM.get(str(uid), 0) > time.time()

def premium_left(uid):
    d = int((PREMIUM.get(str(uid), 0) - time.time()) / 86400)
    return max(d, 0)

def send(method, data):
    try:
        return requests.post(TG + "/" + method, json=data, timeout=15)
    except Exception:
        return None

def send_message(chat_id, text, keyboard=None):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if keyboard:
        payload["reply_markup"] = json.dumps(keyboard)
    send("sendMessage", payload)

def fetch_all():
    usd_rate = 90.0
    data = {"currencies": [], "crypto": [], "metals": []}
    try:
        r = requests.get("https://www.cbr-xml-daily.ru/daily_json.js", timeout=10)
        js = r.json().get("Valute", {})
        for code in CUR_CODES:
            if code in js:
                v = js[code]
                rate = v["Value"] / v["Nominal"]
                prev = v["Previous"] / v["Nominal"]
                chg = (rate - prev) / prev * 100 if prev else 0
                data["currencies"].append({"code": code, "name": v["Name"], "rate": round(rate, 2), "chg": round(chg, 2)})
                if code == "USD":
                    usd_rate = rate
                HIST.setdefault(code, []).append(rate)
                if len(HIST[code]) > 100:
                    HIST[code] = HIST[code][-100:]
    except Exception:
        pass
    try:
        ids = ",".join(c[0] for c in CRYPTO)
        r = requests.get("https://api.coingecko.com/api/v3/simple/price",
                         params={"ids": ids, "vs_currencies": "usd", "include_24hr_change": "true"}, timeout=10)
        p = r.json()
        for gid, sym, name in CRYPTO:
            if gid in p:
                usd = p[gid].get("usd", 0)
                chg = p[gid].get("usd_24h_change", 0) or 0
                data["crypto"].append({"sym": sym, "name": name, "usd": usd, "rub": round(usd * usd_rate, 2), "chg": round(chg, 2)})
                HIST.setdefault(sym, []).append(usd)
                if len(HIST[sym]) > 100:
                    HIST[sym] = HIST[sym][-100:]
    except Exception:
        pass
    for sym, name in METALS:
        try:
            r = requests.get("https://api.gold-api.com/price/" + sym, timeout=10)
            usd_oz = r.json().get("price") or FALLBACK_METALS[sym]
        except Exception:
            usd_oz = FALLBACK_METALS[sym]
        rub_g = usd_oz * usd_rate / 31.1035
        data["metals"].append({"sym": sym, "name": name, "usd_oz": round(usd_oz, 2), "rub_g": round(rub_g, 2)})
        HIST.setdefault(sym, []).append(usd_oz)
        if len(HIST[sym]) > 100:
            HIST[sym] = HIST[sym][-100:]
    return data

def do_forecast(sym):
    sym = sym.upper()
    prices = HIST.get(sym) or []
    if len(prices) < 3:
        return None
    rets = [(prices[i + 1] - prices[i]) / prices[i] for i in range(len(prices) - 1)]
    n = len(rets)
    mu = sum(rets) / n
    sigma = math.sqrt(sum((r - mu) * (r - mu) for r in rets) / n)
    price = prices[-1]
    horizon = 7
    expected = price * math.exp(horizon * math.log1p(mu))
    spread = 1.645 * sigma * price * math.sqrt(horizon)
    return {"sym": sym, "price": round(price, 2), "expected": round(expected, 2),
            "low": round(expected - spread, 2), "high": round(expected + spread, 2)}

PAGE = """<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Курс Валют PRO</title>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>
body{font-family:sans-serif;background:#10141f;color:#eef1f7;margin:0;padding:12px}
h1{font-size:20px;margin:6px 0}
.card{background:#1a2130;border-radius:14px;padding:10px 12px;margin:8px 0}
.row{display:flex;justify-content:space-between;align-items:center;padding:6px 0;border-bottom:1px solid #26304a;gap:8px}
.up{color:#38d67a}.down{color:#ff5f6d}.muted{color:#8fa0bf;font-size:13px}
.tabs{display:flex;gap:6px;flex-wrap:wrap;margin:10px 0}
.tab{padding:8px 12px;border-radius:10px;background:#1a2130;cursor:pointer}
.tab.on{background:#2f6bff}
input{background:#0d1220;color:#fff;border:1px solid #2c3a5c;border-radius:8px;padding:8px;width:70px}
.big{padding:10px 14px;border-radius:10px;background:#2f6bff;border:none;color:#fff;font-size:15px}
.btn{padding:8px 12px;border-radius:10px;background:#24304d;border:1px solid #2c3a5c;color:#fff;cursor:pointer}
#msg{color:#ffd76a;font-size:14px;margin:8px 0;min-height:18px}
</style></head><body>
<h1>💱 Курс Валют PRO</h1>
<div class="tabs">
<div class="tab on" data-t="home">🏠 Главная</div>
<div class="tab" data-t="cur">💱 Валюты</div>
<div class="tab" data-t="cry">₿ Крипта</div>
<div class="tab" data-t="met">🥇 Металлы</div>
<div class="tab" data-t="port">👛 Портфель</div>
</div>
<div id="msg"></div>
<div id="content"></div>
<script>
const tg = window.Telegram.WebApp;
tg.expand();
const uid = (tg.initDataUnsafe && tg.initDataUnsafe.user) ? tg.initDataUnsafe.user.id : 0;
let D = null;
let curTab = 'home';
function fmt(x){ return (x >= 1000 ? x.toLocaleString('ru-RU') : x); }
async function load(){
  try{
    const r = await fetch('/api/data');
    D = await r.json();
    render(curTab);
  }catch(e){ document.getElementById('msg').textContent = 'Не удалось загрузить данные'; }
}
function showForecast(sym){
  fetch('/api/forecast?uid=' + uid + '&sym=' + sym).then(r=>r.json()).then(f=>{
    if(f.error){
      document.getElementById('msg').textContent = '🔮 Прогнозы доступны с Premium. Напиши /premium боту!';
    } else {
      document.getElementById('msg').textContent = '🔮 Прогноз на 7 дней: ' + f.expected + ' (от ' + f.low + ' до ' + f.high + ')';
    }
  });
}
function row(a, b, c){ return '<div class="row"><span>'+a+'</span><span>'+b+'</span><span>'+c+'</span></div>'; }
function frow(sym, a, b, c){
  return '<div class="row"><span>'+a+'</span><span>'+b+'</span><span>'+c+'</span></div>' +
         '<div class="row"><button class="btn" onclick="showForecast(\\''+sym+'\\')">🔮 Прогноз</button></div>';
}
async function render(t){
  const el = document.getElementById('content');
  if(t=='home'){
    let h = '<div class="card"><b>Обзор рынка</b><br>';
    (D.crypto||[]).slice(0,4).forEach(c=>{ h += row(c.sym, fmt(c.usd)+' $', (c.chg>=0?'▲ ':'▼ ')+Math.abs(c.chg).toFixed(1)+'%'); });
    (D.currencies||[]).slice(0,3).forEach(c=>{ h += row(c.code, fmt(c.rate)+' ₽', (c.chg>=0?'▲ ':'▼ ')+Math.abs(c.chg).toFixed(1)+'%'); });
    h += '</div>';
    el.innerHTML = h; return;
  }
  if(t=='cur'){
    let h = '<div class="card"><b>Курсы к рублю</b>';
    (D.currencies||[]).forEach(c=>{ h += frow(c.code, c.name, fmt(c.rate)+' ₽', (c.chg>=0?'▲ ':'▼ ')+Math.abs(c.chg).toFixed(1)+'%'); });
    h += '</div>'; el.innerHTML = h; return;
  }
  if(t=='cry'){
    let h = '<div class="card"><b>Криптовалюты</b>';
    (D.crypto||[]).forEach(c=>{ h += frow(c.sym, c.name, fmt(c.usd)+' $ / '+fmt(c.rub)+' ₽', (c.chg>=0?'▲ ':'▼ ')+Math.abs(c.chg).toFixed(1)+'%'); });
    h += '</div>'; el.innerHTML = h; return;
  }
  if(t=='met'){
    let h = '<div class="card"><b>Драгоценные металлы</b>';
    (D.metals||[]).forEach(m=>{ h += frow(m.sym, m.name, fmt(m.usd_oz)+' $/унция', fmt(m.rub_g)+' ₽/г'); });
    h += '</div>'; el.innerHTML = h; return;
  }
  if(t=='port'){
    let items = [];
    try{
      const r = await fetch('/api/portfolio?uid=' + uid);
      const p = await r.json();
      items = p.items || [];
    }catch(e){}
    let h = '<div class="card"><b>Мой портфель</b><br>';
    if(items.length==0){ h += '<span class="muted">Пока пусто. Добавь активы ниже.</span>'; }
    items.forEach(i=>{ h += row(i.sym, i.amt, fmt(i.usd)+' $'); });
    h += '</div>';
    h += '<div class="card"><b>Добавить актив</b><br>';
    h += 'Символ: <input id="ps" placeholder="BTC"> Кол-во: <input id="pa" placeholder="0.5"> ';
    h += '<button class="big" onclick="addAsset()">Добавить</button>';
    h += '<br><br><button class="btn" onclick="exportCsv()">📄 Экспорт в файл (Premium)</button></div>';
    el.innerHTML = h; return;
  }
}
async function addAsset(){
  const sym = document.getElementById('ps').value.toUpperCase();
  const amt = parseFloat(document.getElementById('pa').value);
  if(!sym || !amt){ document.getElementById('msg').textContent = 'Введи символ и количество'; return; }
  await fetch('/api/portfolio', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({uid: uid, sym: sym, amt: amt})});
  render('port');
}
function exportCsv(){
  window.open('/api/export?uid=' + uid, '_blank');
}
document.querySelectorAll('.tab').forEach(t=>{
  t.onclick = ()=>{ document.querySelectorAll('.tab').forEach(x=>x.classList.remove('on'));
  t.classList.add('on'); curTab = t.dataset.t; render(curTab); };
});
load();
setInterval(load, 60000);
</script></body></html>"""

@app.route("/")
def index():
    return Response(PAGE, mimetype="text/html")

@app.route("/api/data")
def api_data():
    try:
        return Response(json.dumps(fetch_all()), mimetype="application/json")
    except Exception:
        return Response(json.dumps({"currencies": [], "crypto": [], "metals": []}), mimetype="application/json")

def build_prices():
    data = fetch_all()
    prices = {}
    for c in data["crypto"]:
        prices[c["sym"]] = c["usd"]
    for m in data["metals"]:
        prices[m["sym"]] = m["usd_oz"]
    for c in data["currencies"]:
        prices[c["code"]] = c["rate"]
    return data, prices

@app.route("/api/portfolio")
def api_port_get():
    uid = request.args.get("uid", "0")
    book = PORTFOLIO.get(uid, {})
    data, prices = build_prices()
    usd_rate = prices.get("USD", 90.0)
    items = []
    for sym, amt in book.items():
        if sym in prices:
            if sym in [m[0] for m in METALS]:
                usd = prices[sym] * amt
            elif sym in [x[1] for x in CRYPTO]:
                usd = prices[sym] * amt
            else:
                usd = prices[sym] * amt / usd_rate
        else:
            usd = 0
        items.append({"sym": sym, "amt": amt, "usd": round(usd, 2)})
    return Response(json.dumps({"items": items}), mimetype="application/json")

@app.route("/api/portfolio", methods=["POST"])
def api_port_post():
    try:
        body = request.get_json(force=True)
        uid = str(body.get("uid", "0"))
        sym = str(body.get("sym", "")).upper()
        amt = float(body.get("amt", 0))
        book = PORTFOLIO.setdefault(uid, {})
        if amt > 0:
            book[sym] = book.get(sym, 0) + amt
        elif amt < 0:
            new = book.get(sym, 0) + amt
            if new <= 0:
                book.pop(sym, None)
            else:
                book[sym] = new
        return Response(json.dumps({"ok": True}), mimetype="application/json")
    except Exception:
        return Response(json.dumps({"ok": False}), mimetype="application/json")

@app.route("/api/export")
def api_export():
    uid = request.args.get("uid", "0")
    if not is_premium(uid):
        return Response("Нужен Premium. Напиши /premium боту в Telegram.", mimetype="text/plain")
    book = PORTFOLIO.get(uid, {})
    data, prices = build_prices()
    usd_rate = prices.get("USD", 90.0)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Актив", "Количество", "Стоимость, $"])
    for sym, amt in book.items():
        if sym in prices:
            if sym in [m[0] for m in METALS] or sym in [x[1] for x in CRYPTO]:
                usd = prices[sym] * amt
            else:
                usd = prices[sym] * amt / usd_rate
        else:
            usd = 0
        w.writerow([sym, amt, round(usd, 2)])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=portfolio.csv"})

@app.route("/api/forecast")
def api_forecast():
    uid = request.args.get("uid", "0")
    sym = request.args.get("sym", "BTC")
    if not is_premium(uid):
        return Response(json.dumps({"error": "premium"}), mimetype="application/json")
    f = do_forecast(sym)
    return Response(json.dumps(f or {"error": "nodata"}), mimetype="application/json")

WELCOME = ("Привет! Я показываю курсы валют, крипту и золото 📊\n\n"
           "Нажми кнопку «📈 Открыть приложение» — там графики, портфель и аналитика.\n\n"
           "🎁 А ещё у меня есть <b>PREMIUM</b> — всего 25 звёзд за 30 дней:\n"
           "🔮 Прогноз цены на 7 дней для любой монеты, валюты и металла\n"
           "📈 Расширенная аналитика: коридор цены и оценка риска\n"
           "📄 Экспорт портфеля в файл одним нажатием\n"
           "⚡ Полный доступ без ограничений\n\n"
           "Напиши /premium, чтобы открыть все возможности!")

def handle(m):
    chat_id = m["chat"]["id"]
    text = (m.get("text") or "").strip().lower()
    kb = {"inline_keyboard": [[{"text": "📈 Открыть приложение", "web_app": {"url": WEBAPP_URL}}]]}
    if text == "/start":
        send_message(chat_id, WELCOME, kb)
    elif text == "/help":
        send_message(chat_id, "Команды:\n/start — открыть приложение\n/premium — оформить Premium\n/forecast BTC — прогноз цены\n/help — эта справка", kb)
    elif text == "/premium":
        if is_premium(chat_id):
            send_message(chat_id, "✨ У тебя уже Premium! Осталось дней: " + str(premium_left(chat_id)))
        else:
            send("sendInvoice", {
                "chat_id": chat_id,
                "title": "Premium на 30 дней",
                "description": "Прогнозы на 7 дней, расширенная аналитика, экспорт портфеля",
                "payload": "premium30",
                "currency": "XTR",
                "prices": [{"label": "Premium 30 дней", "amount": 25}]
            })
    elif text.startswith("/forecast"):
        parts = text.split()
        sym = parts[1].upper() if len(parts) > 1 else "BTC"
        if not is_premium(chat_id):
            send_message(chat_id, "🔮 Прогнозы доступны с Premium!\nНапиши /premium — всего 25 звёзд за 30 дней прогнозов, аналитики и экспорта.", kb)
        else:
            f = do_forecast(sym) or do_forecast("BTC")
            if f:
                send_message(chat_id, "🔮 Прогноз на 7 дней: " + f["sym"] +
                             "\nСейчас: " + str(f["price"]) +
                             "\nОжидается: " + str(f["expected"]) +
                             "\nКоридор: от " + str(f["low"]) + " до " + str(f["high"]))
            else:
                send_message(chat_id, "Пока не хватает данных для прогноза, попробуй чуть позже.")
    else:
        send_message(chat_id, "Напиши /start, чтобы открыть приложение, или /premium — чтобы узнать про Premium.", kb)

def bot_loop():
    offset = 0
    while True:
        try:
            r = requests.get(TG + "/getUpdates?timeout=30&offset=" + str(offset), timeout=40)
            if r is not None and r.status_code == 200:
                for u in r.json().get("result", []):
                    offset = u["update_id"] + 1
                    if u.get("pre_checkout_query"):
                        send("answerPreCheckoutQuery", {"pre_checkout_query_id": u["pre_checkout_query"]["id"], "ok": True})
                    if u.get("message"):
                        m = u["message"]
                        if m.get("successful_payment"):
                            PREMIUM[str(m["chat"]["id"])] = time.time() + 30 * 86400
                            send_message(m["chat"]["id"], "🎉 Оплата прошла! Premium активен на 30 дней.\nТеперь доступны: /forecast и прогнозы в приложении.")
                        else:
                            handle(m)
        except Exception:
            time.sleep(3)

threading.Thread(target=bot_loop, daemon=True).start()
fetch_all()
app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))