import os
import time
import threading
import requests
from flask import Flask

TOKEN = os.getenv("TELEGRAM_TOKEN")

app = Flask(__name__)

COINS = {
    "BTC": "BTCUSDT",
    "ETH": "ETHUSDT",
    "XRP": "XRPUSDT"
}

last_signals = {}

def send_message(text):
    if not TOKEN:
        return

    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"

    try:
        requests.post(
            url,
            json={"chat_id": CHAT_ID, "text": text},
            timeout=15
        )
    except Exception as e:
        print(e)


CHAT_ID = os.getenv("CHAT_ID")


def get_prices(symbol):
    url = "https://api.binance.com/api/v3/klines"

    data = requests.get(
        url,
        params={
            "symbol": symbol,
            "interval": "1h",
            "limit": 50
        },
        timeout=15
    ).json()

    return [float(x[4]) for x in data]


def get_nobitex_price(coin):
    url = "https://apiv2.nobitex.ir/market/stats"

    response = requests.get(
        url,
        params={
            "srcCurrency": coin.lower(),
            "dstCurrency": "usdt"
        },
        timeout=15
    )

    data = response.json()
    market = data["stats"][f"{coin.lower()}-usdt"]

    return float(market["latest"])


def ema(values, period):
    result = sum(values[:period]) / period

    for value in values[period:]:
        result = (
            value * (2 / (period + 1))
            + result * (1 - 2 / (period + 1))
        )

    return result


def analyze(coin, symbol):
    prices = get_prices(symbol)

    fast = ema(prices, 9)
    slow = ema(prices, 21)

    change = (
        (prices[-1] - prices[-2])
        / prices[-2]
    ) * 100

    local_price = get_nobitex_price(coin)
    global_price = prices[-1]

    signal = None

    if fast > slow and 0 < change < 3:
        signal = "BUY"

    elif fast < slow and -3 < change < 0:
        signal = "SELL"

    if signal and last_signals.get(coin) != signal:

        message = (
            f"🔔 سیگنال {coin}\n\n"
            f"نوع سیگنال: {signal}\n"
            f"قیمت جهانی: {global_price}\n"
            f"قیمت نوبیتکس: {local_price}\n"
            f"تغییر یک‌ساعته: {change:.2f}%\n\n"
            "⚠️ قبل از معامله بررسی کنید.\n"
            "این سیگنال تضمین سود نیست."
        )

        send_message(message)
        last_signals[coin] = signal


def scanner():
    while True:
        for coin, symbol in COINS.items():
            try:
                analyze(coin, symbol)
            except Exception as e:
                print(f"{coin}: {e}")

        time.sleep(60)


def telegram_listener():
    offset = None

    while True:
        try:
            url = f"https://api.telegram.org/bot{TOKEN}/getUpdates"

            response = requests.get(
                url,
                params={"offset": offset, "timeout": 20},
                timeout=30
            ).json()

            for update in response.get("result", []):
                offset = update["update_id"] + 1

                message = update.get("message", {})
                chat_id = str(message.get("chat", {}).get("id"))
                command = message.get("text", "")

                if chat_id != CHAT_ID:
                    continue

                if command == "/start":
                    send_message(
                        "ربات سیگنال ارز دیجیتال فعال شد! 🤖"
                    )

                elif command == "/status":
                    send_message(
                        "ربات فعال است.\n"
                        "ارزها: BTC، ETH، XRP\n"
                        "بررسی هر ۶۰ ثانیه"
                    )

        except Exception as e:
            print("Telegram error:", e)
            time.sleep(5)


@app.route("/")
def home():
    return "Crypto Signal Bot is running!"


if __name__ == "__main__":
    threading.Thread(
        target=scanner,
        daemon=True
    ).start()

    threading.Thread(
        target=telegram_listener,
        daemon=True
    ).start()

    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000))
  )
