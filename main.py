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

ENTRY_FEE_RATE = 0.002
EXIT_FEE_RATE = 0.002

paper_balance = INITIAL_BALANCE
saved_profit = 0.0

DATA_FILE = "bot_data.json"

open_positions = {}
closed_positions = []

API = "https://apiv2.nobitex.ir"

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")

lock = threading.RLock()

session = requests.Session()

telegram_offset = None
telegram_chat_id = CHAT_ID

started = False


# =========================
# SAVE STATE
# =========================

def save_state():

    with lock:

        data = {
            "paper_balance": paper_balance,
            "saved_profit": saved_profit,
            "open_positions": open_positions,
            "closed_positions": closed_positions
        }

        try:

            temp_file = DATA_FILE + ".tmp"

            with open(temp_file, "w") as file:
                json.dump(data, file)

            os.replace(temp_file, DATA_FILE)

        except Exception as e:

            print("Save state error:", e)


# =========================
# LOAD STATE
# =========================

def load_state():

    global paper_balance
    global saved_profit
    global open_positions
    global closed_positions

    try:

        with lock:

            if not os.path.exists(DATA_FILE):
                print("No previous state found.")
                return

            with open(DATA_FILE, "r") as file:
                data = json.load(file)

            paper_balance = float(
                data.get("paper_balance", INITIAL_BALANCE)
            )

            saved_profit = float(
                data.get("saved_profit", 0.0)
            )

            open_positions = data.get(
                "open_positions", {}
            )

            closed_positions = data.get(
                "closed_positions", []
            )

        print("Previous state loaded successfully!")

    except Exception as e:

        print("Load state error:", e)


load_state()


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

        response.raise_for_status()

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
            "حالت معاملات: آزمایشی\n"
            "سرمایه اولیه: 20 USDT\n"
            "مبلغ هر معامله: 2 USDT\n\n"
            "استراتژی: EMA + RSI + MACD + Volume\n\n"
            "/start - شروع\n"
            "/status - وضعیت حساب\n"
            "/help - راهنما\n\n"
            "هیچ سفارش واقعی ثبت نمی‌شود."
        )

    elif text.startswith("/status"):

        market_data = {}

        for symbol, info in get_markets():

            market_data[symbol.upper()] = info

        with lock:

            balance = paper_balance
            profit = saved_profit

            positions = len(open_positions)
            closed = len(closed_positions)

            invested = sum(
                p["amount"]
                for p in open_positions.values()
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

                info = market_data.get(symbol.upper(), {})

                latest = info.get("latest")

                if latest is not None:

                    current_price = float(latest)

                    current_text = f"{current_price:.8f}"

                else:

                    current_price = position["entry"]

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

            f"📈 سود و زیان معاملات بسته: {total_pnl:.4f} USDT\n"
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
# TELEGRAM LISTENER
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

            if not symbol.lower().endswith("-usdt"):
                continue

            if info.get("isClosed"):
                continue

            markets.append((symbol, info))

        return markets

    except Exception as e:

        print("Market error:", e)

        return []


# =========================
# PRICE HISTORY + VOLUME
# =========================

def get_market_data(symbol):

    now = int(time.time())

    try:

        response = requests.get(

            f"{API}/market/udf/history",

            params={

                "symbol": symbol.replace("-", "").upper(),

                "resolution": 60,

                "from": now - 60 * 60 * 100,

                "to": now

            },

            timeout=20

        )

        response.raise_for_status()

        data = response.json()

        if data.get("s") != "ok":
            return [], []

        prices = [
            float(x)
            for x in data.get("c", [])
        ]

        volumes = [
            float(x)
            for x in data.get("v", [])
        ]

        if len(volumes) != len(prices):
            volumes = []

        return prices, volumes

    except Exception as e:

        print(symbol, "History error:", e)

        return [], []


# =========================
# EMA
# =========================

def ema(values, period):

    if len(values) < period:
        return None

    result = sum(values[:period]) / period

    multiplier = 2 / (period + 1)

    for value in values[period:]:

        result = (
            value * multiplier
            + result * (1 - multiplier)
        )

    return result


# =========================
# EMA SERIES
# =========================

def ema_series(values, period):

    if len(values) < period:
        return []

    result = sum(values[:period]) / period

    output = [None] * (period - 1)

    output.append(result)

    multiplier = 2 / (period + 1)

    for value in values[period:]:

        result = (
            value * multiplier
            + result * (1 - multiplier)
        )

        output.append(result)

    return output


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

        if avg_gain == 0:
            return 50

        return 100

    rs = avg_gain / avg_loss

    return 100 - (100 / (1 + rs))


# =========================
# MACD
# =========================

def calculate_macd(values):

    if len(values) < 35:
        return None

    fast_line = ema_series(values, 12)

    slow_line = ema_series(values, 26)

    macd_values = []

    for fast, slow in zip(fast_line, slow_line):

        if fast is None or slow is None:
            continue

        macd_values.append(fast - slow)

    if len(macd_values) < 9:
        return None

    signal_values = ema_series(macd_values, 9)

    macd = macd_values[-1]

    signal = signal_values[-1]

    if signal
