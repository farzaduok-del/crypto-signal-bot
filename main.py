import os
import time
import threading
import requests
from datetime import datetime
from flask import Flask

app = Flask(__name__)

# =========================
# SETTINGS
# =========================

PAPER_TRADING = True
INITIAL_BALANCE = 20.0
TRADE_AMOUNT_USD = 2.0

paper_balance = INITIAL_BALANCE

open_positions = {}
closed_positions = []
last_signals = set()

API = "https://apiv2.nobitex.ir"

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")

lock = threading.RLock()
started = False

session = requests.Session()


@app.route("/")
def home():
    return "Nobitex Smart Bot Running!"


# =========================
# TELEGRAM
# =========================

def send_message(text):

    if not TOKEN or not CHAT_ID:
        print("Telegram settings missing")
        return

    try:
        response = session.post(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            json={
                "chat_id": CHAT_ID,
                "text": text
            },
            timeout=20
        )

        response.raise_for_status()

    except Exception as e:
        print("Telegram error:", e)


# =========================
# MARKETS
# =========================

def get_markets():

    try:
        response = session.get(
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

        return markets

    except Exception as e:
        print("Market error:", e)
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

    with lock:

        if symbol in open_positions:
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
            "strategy": strategy,
            "time": datetime.utcnow().isoformat()

        }

    send_message(
        f"🧪 PAPER BUY - {strategy}\n\n"
        f"ارز: {symbol.upper()}\n"
        f"قیمت ورود: {price:.8f}\n"
        f"سرمایه: {amount:.2f} USDT\n"
        f"حد سود: {price * 1.02:.8f}\n"
        f"حد ضرر: {price * 0.99:.8f}\n\n"
        "معامله کاملاً آزمایشی است."
    )


# =========================
# CLOSE PAPER TRADE
# =========================

def close_trade(symbol, price, reason):

    global paper_balance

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

        paper_balance += exit_value - exit_fee
