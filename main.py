import os
import time
import threading
import requests
import json

from datetime import datetime
from flask import Flask

app = Flask(__name__)

# =========================
# SETTINGS
# =========================

PAPER_TRADING = True

INITIAL_BALANCE = 20.0
TRADE_AMOUNT_USD = 2.0
MAX_OPEN_TRADES = 5

paper_balance = INITIAL_BALANCE
saved_profit = 0.0

DATA_FILE = "bot_data.json"

open_positions = {}
closed_positions = []

API = "https://apiv2.nobitex.ir"

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")

lock = threading.RLock()

def save_state():

  with lock:

    data = {
      "paper_balance": paper_balance,
      "saved_profit": saved_profit,
      "open_positions": open_positions,
      "closed_positions": closed_positions
    }

    try:

      with open(DATA_FILE, "w") as file:
        json.dump(data, file)

    except Exception as e:
      print("Save state error:", e)
def load_state():

  global paper_balance
  global saved_profit
  global open_positions
  global closed_positions

  try:

     with lock:

       if not os.path.exists(DATA_FILE):
          return

       with open(DATA_FILE, "r") as file:
         data = json.load(file)

       paper_balance = float(
         data.get("paper_balance", INITIAL_BALANCE)
       )
       saved_profit = float(
         data.get("saved_profit", 0.0)
       )

       open_positions = data.get("open_positions", {})

       closed_positions = data.get("closed_positions", [])

     print("Previous state loaded successfully!")

  except Exception as e:

     print("Load state error:", e)


load_state()
session = requests.Session()
telegram_offset = None
telegram_chat_id = CHAT_ID

started = False


# =========================
# FLASK
# =========================

@app.route("/")
def home():
    return "Nobitex Smart Bot Running!"


# =========================
# TELEGRAM SEND
# =========================

def send_message(text):

    global telegram_chat_id

    if not TOKEN:
        print("TELEGRAM_TOKEN missing")
        return

    if not telegram_chat_id:
        print("CHAT_ID missing")
        return

    try:

        response = requests.post(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            json={
                "chat_id": telegram_chat_id,
                "text": text
            },
            timeout=20
        )

        data = response.json()

        if not data.get("ok"):
            print("Telegram error:", data)

    except Exception as e:
        print("Telegram send error:", e)


# =========================
# TELEGRAM COMMANDS
# =========================

def handle_message(message):

    global telegram_chat_id

    text = message.get("text", "").strip()

    print("Telegram command:", text)

    chat_id = str(message["chat"]["id"])

    if CHAT_ID and chat_id != str(CHAT_ID):
        print("Unauthorized Telegram chat")
        return

    telegram_chat_id = chat_id

    if text.startswith("/start"):

        send_message(
            "سلام! ربات هوشمند نوبیتکس فعال شد. 🚀\n\n"
            "وضعیت: فعال\n"
            "حالت معاملات: آزمایشی\n"
            "سرمایه اولیه: 20 USDT\n"
            "مبلغ هر معامله: 2 USDT\n\n"
            "دستورات:\n"
            "/start - شروع ربات\n"
            "/status - وضعیت حساب\n"
            "/help - راهنما\n\n"
            "هیچ سفارش واقعی ثبت نمی‌شود."
        )

  elif text.startswith("/status"):

    market_data = dict(get_markets())

    with lock:

        balance = paper_balance
        profit = saved_profit

        positions = len(open_positions)
        closed = len(closed_positions)

        invested = sum(
            p["amount"] for p in open_positions.values()
        )

        total_pnl = sum(
            float(p.get("pnl", 0))
            for p in closed_positions
        )

        wins = sum(
            1 for p in closed_positions
            if float(p.get("pnl", 0)) > 0
        )

        losses = sum(
            1 for p in closed_positions
            if float(p.get("pnl", 0)) < 0
        )

        position_details = []

        for symbol, position in open_positions.items():

            info = market_data.get(symbol, {})
            latest = info.get("latest")

            if latest is not None:
                current_price = float(latest)
                current_text = f"{current_price:.8f}"
            else:
                current_text = "دریافت نشد"

            position_details.append(
                f"\nارز: {symbol.upper()}\n"
                f"قیمت ورود: {position['entry']:.8f}\n"
                f"قیمت فعلی: {current_text}\n"
                f"حد سود: {position['target']:.8f}\n"
                f"حد ضرر: {position['stop']:.8f}\n"
            )

    details = "".join(position_details)

    if not details:
        details = "\nهیچ معامله بازی وجود ندارد."

    send_message(
        "📊 گزارش کامل ربات\n\n"
        f"💰 موجودی آزاد: {balance:.4f} USDT\n"
        f"📌 سرمایه درگیر: {invested:.4f} USDT\n"
        f"🏦 سود ذخیره‌شده: {profit:.4f} USDT\n\n"
        f"📈 مجموع سود و زیان: {total_pnl:.4f} USDT\n"
        f"🟢 معاملات موفق: {wins}\n"
        f"🔴 معاملات ناموفق: {losses}\n"
        f"📊 معاملات بسته: {closed}\n"
        f"🔓 معاملات باز: {positions}\n\n"
        "حالت: آزمایشی\n\n"
        "📌 جزئیات معاملات باز:\n"
        f"{details}"
    )

    elif text.startswith("/help"):

        send_message(
            "راهنمای ربات:\n\n"
            "/start - شروع\n"
            "/status - موجودی و معاملات\n"
            "/help - راهنما"
        )

# =========================
# TELEGRAM POLLING
# =========================

def telegram_listener():

    global telegram_offset

    if not TOKEN:
        print("Telegram token missing!")
        return

    print("Telegram listener started")

    try:
        requests.post(
            f"https://api.telegram.org/bot{TOKEN}/deleteWebhook",
            timeout=15
        )
    except Exception as e:
        print("Webhook reset error:", e)

    while True:

        try:

            response = requests.get(
                f"https://api.telegram.org/bot{TOKEN}/getUpdates",
                params={
                    "offset": telegram_offset,
                    "timeout": 25,
                    "allowed_updates": ["message"]
                },
                timeout=35
            )

            data = response.json()

            if not data.get("ok"):
                print("Telegram polling error:", data)
                time.sleep(5)
                continue

            for update in data.get("result", []):

                print("Telegram update received!")

                telegram_offset = update["update_id"] + 1

                message = update.get("message")

                if message:
                    handle_message(message)

        except Exception as e:

            print("Telegram listener error:", e)

            time.sleep(5)


# =========================
# MARKETS
# =========================

def get_markets():

    try:

        response = requests.get(
            f"{API}/market/stats",
            timeout=20
        )

        response.raise_for_status()

        stats = response.json().get("stats", {})

        markets = []

        for symbol, info in stats.items():

            if not symbol.endswith("-usdt"):
                continue

            if info.get("isClosed"):
                continue

            markets.append((symbol, info))

        print("Markets found:", len(markets))

        return markets

    except Exception as e:

        print("Market error:", e)

        return []


# =========================
# PRICE HISTORY
# =========================

def get_prices(symbol):

    now = int(time.time())

    try:

        response = requests.get(
            f"{API}/market/udf/history",
            params={
                "symbol": symbol.replace("-", "").upper(),
                "resolution": 60,
                "from": now - 60 * 60 * 60,
                "to": now
            },
            timeout=20
        )

        response.raise_for_status()

        data = response.json()

        if data.get("s") != "ok":
            return []

        return [
            float(price)
            for price in data.get("c", [])
        ]

    except Exception as e:

        print(symbol, "History error:", e)

        return []


# =========================
# EMA
# =========================

def ema(values, period):

    if len(values) < period:
        return None

    result = sum(values[:period]) / period

    for value in values[period:]:

        result = (
            value * 2 / (period + 1)
            + result * (1 - 2 / (period + 1))
        )

    return result


# =========================
# RSI
# =========================

def calculate_rsi(values, period=14):

    if len(values) <= period:
        return None

    gains = []
    losses = []

    for i in range(1, len(values)):

        change = values[i] - values[i - 1]

        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):

        avg_gain = (
            avg_gain * (period - 1) + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1) + losses[i]
        ) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss

    return 100 - (100 / (1 + rs))


# =========================
# OPEN PAPER TRADE
# =========================

def open_trade(symbol, price, strategy):

    global paper_balance

    if price <= 0:
        return

    with lock:

        if symbol in open_positions:
            return

        if len(open_positions) >= MAX_OPEN_TRADES:
            return

        amount = TRADE_AMOUNT_USD

        entry_fee = amount * 0.002

        if paper_balance < amount + entry_fee:
            return

        quantity = amount / price

        paper_balance -= amount + entry_fee

        open_positions[symbol] = {

            "entry": price,
            "quantity": quantity,
            "amount": amount,
            "entry_fee": entry_fee,
            "target": price * 1.02,
            "stop": price * 0.99,
            "strategy": strategy

        }    

        save_state()

    send_message(
        f"🟢 PAPER BUY\n\n"
        f"ارز: {symbol.upper()}\n"
        f"قیمت ورود: {price:.8f}\n"
        f"مبلغ: {amount:.2f} USDT\n"
        f"حد سود: {price * 1.02:.8f}\n"
        f"حد ضرر: {price * 0.99:.8f}\n\n"
        "معامله آزمایشی است."
    )


# =========================
# CLOSE PAPER TRADE
# =========================

def close_trade(symbol, price, reason):

    global paper_balance
    global saved_profit

    with lock:

        position = open_positions.get(symbol)

        if not position:
            return

        amount = position["amount"]
        quantity = position["quantity"]

        exit_value = quantity * price

        exit_fee = exit_value * 0.002

        pnl = (
            exit_value
            - amount
            - position["entry_fee"]
            - exit_fee
        )

        paper_balance += amount + position["entry_fee"] + min(pnl, 0)

        if pnl > 0:
           saved_profit += pnl


        closed_positions.append({

            "symbol": symbol,
            "pnl": pnl,
            "reason": reason,
            "time": datetime.utcnow().isoformat()

        })

        del open_positions[symbol]

        save_state()

    send_message(
        f"🔴 PAPER SELL\n\n"
        f"ارز: {symbol.upper()}\n"
        f"قیمت خروج: {price:.8f}\n"
        f"نتیجه: {pnl:.4f} USDT\n"
        f"سود ذخیره‌شده: {saved_profit:.4f} USDT\n"
        f"سرمایه معاملاتی: {paper_balance:.4f} USDT\n"
        f"دلیل: {reason}\n\n"
        "معامله آزمایشی بسته شد."
    )


# =========================
# ANALYZE MARKET
# =========================

def analyze(symbol):

    prices = get_prices(symbol)

    if len(prices) < 30:
        return

    price = prices[-1]

    fast = ema(prices, 9)
    slow = ema(prices, 21)

    rsi = calculate_rsi(prices)

    if fast is None or slow is None or rsi is None:
        return

    with lock:
        position = open_positions.get(symbol)

    if position:

        if price >= position["target"]:

            close_trade(symbol, price, "Take Profit")

        elif price <= position["stop"]:

            close_trade(symbol, price, "Stop Loss")

        return

    if fast > slow and 40 < rsi < 65:

        open_trade(
            symbol,
            price,
            "EMA + RSI"
        )


# =========================
# TRADING LOOP
# =========================

def trading_loop():

    print("Smart trading bot started!")

    while True:

        try:

            markets = get_markets()

            for symbol, info in markets:

                analyze(symbol)

                time.sleep(0.25)

        except Exception as e:

            print("Trading error:", e)

        time.sleep(180)


# =========================
# START BACKGROUND THREADS
# =========================

def start_background():

    global started

    if started:
        return

    started = True

    threading.Thread(
        target=telegram_listener,
        daemon=True
    ).start()

    threading.Thread(
        target=trading_loop,
        daemon=True
    ).start()


start_background()
