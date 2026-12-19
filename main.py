import os
import time
import threading
import requests
from flask import Flask

app = Flask(__name__)
# Paper Trading Settings
PAPER_TRADING = True

TRADE_AMOUNT_USD = 2

paper_balance = 20

open_positions = {}

closed_positions = []
@app.route("/")
def home():
    return "Nobitex Signal Bot is Running!"
from datetime import datetime, timedelta

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")

API = "https://apiv2.nobitex.ir"

last_signals = set()


def send_message(text):
    if not TOKEN or not CHAT_ID:
        print("Telegram settings missing")
        return

    try:
        requests.post(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            json={
                "chat_id": CHAT_ID,
                "text": text
            },
            timeout=20
        )
    except Exception as e:
        print("Telegram error:", e)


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
            if symbol == "global":
                continue

            if not (symbol.endswith("-rls")
                    or symbol.endswith("-usdt")):
                continue

            if info.get("isClosed"):
                continue

            markets.append((symbol, info))

        return markets

    except Exception as e:
        print("Market error:", e)
        return []


def ema(values, period):
    result = sum(values[:period]) / period

    for value in values[period:]:
        result = (
            value * 2 / (period + 1)
            + result * (1 - 2 / (period + 1))
        )

    return result


def analyze(symbol, info):
    try:
        now = int(time.time())
        start = now - (60 * 60 * 50)

        base, quote = symbol.split("-")

        if quote == "rls":
            quote = "IRT"

        market_symbol = (base + quote).upper()

        response = requests.get(
          f"{API}/market/udf/history",
          params={
            "symbol": market_symbol,
            "resolution": "60",
            "from": start,
            "to": now
          },
          headers={
            "Accept": "application/json",
            "User-Agent": "TraderBot/CryptoSignalBot-1.0"
          },
          timeout=20
        )

        response.raise_for_status()
        data = response.json()

        if data.get("s") != "ok":
            return

        prices = [float(x) for x in data.get("c", [])]

        if len(prices) < 25:
            return

        fast = ema(prices, 9)
        slow = ema(prices, 21)

        change = (
            (prices[-1] - prices[-2])
            / prices[-2]
        ) * 100

        price = float(info.get("latest", 0))

        if price <= 0:
            return

        signal = None

        if fast > slow and 0 < change < 3:
            signal = "BUY"

        elif fast < slow and -3 < change < 0:
            signal = "SELL"

        if not signal:
            return

        key = f"{symbol}-{signal}"

        if key in last_signals:
            return

        last_signals.add(key)

        if len(last_signals) > 500:
            last_signals.clear()

        if signal == "BUY":
            target = price * 1.02
            stop = price * 0.99
        else:
            target = price * 0.98
            stop = price * 1.01

        message = (
            f"🔔 سیگنال {signal}\n\n"
            f"ارز: {symbol.upper()}\n"
            f"قیمت فعلی: {price:,.2f}\n"
            f"حد سود: {target:,.2f}\n"
            f"حد ضرر: {stop:,.2f}\n"
            f"تغییر یک‌ساعته: {change:.2f}%\n\n"
            "⚠️ این سیگنال تضمین سود نیست."
        )

        send_message(message)

    except Exception as e:
        print(symbol, e)


def scanner():
    while True:
        try:
            markets = get_markets()

            print("Markets found:", len(markets))

            for symbol, info in markets:
                analyze(symbol, info)
                time.sleep(0.5)

        except Exception as e:
            print("Scanner error:", e)

        time.sleep(300)


def telegram_listener():
    offset = None

    while True:
        try:
            response = requests.get(
                f"https://api.telegram.org/bot{TOKEN}/getUpdates",
                params={
                    "offset": offset,
                    "timeout": 20
                },
                timeout=30
            )

            data = response.json()

            for update in data.get("result", []):
                offset = update["update_id"] + 1

                msg = update.get("message", {})

                chat = str(
                    msg.get("chat", {}).get("id", "")
                )

                command = msg.get("text", "")

                if chat != CHAT_ID:
                    continue

                if command == "/start":
                    send_message(
                        "ربات هوشمند نوبیتکس فعال است! 🤖"
                    )

                elif command == "/status":
                    send_message(
                        "ربات فعال است.\n"
                        "بازارهای تومانی و تتری بررسی می‌شوند."
                    )

        except Exception as e:
            print("Telegram error:", e)
            time.sleep(5)


def start():
    threading.Thread(
        target=scanner,
        daemon=True
    ).start()

    threading.Thread(
        target=telegram_listener,
        daemon=True
    ).start()

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 10000)))

start()
