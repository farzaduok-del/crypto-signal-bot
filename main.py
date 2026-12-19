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

lock = threading.Lock()
started = False

session = requests.Session()


# =========================
# FLASK
# =========================

@app.route("/")
def home():
    return "Nobitex Smart Trading Bot is Running!"


# =========================
# TELEGRAM
# =========================

def send_message(text):

    if not TOKEN or not CHAT_ID:
        print("Telegram settings missing")
        return

    try:
        session.post(
            f"https://api.telegram.org/bot{TOKEN}/sendMessage",
            json={
                "chat_id": CHAT_ID,
                "text": text
            },
            timeout=20
        )

    except Exception as e:
        print("Telegram error:", e)


# =========================
# MARKET DATA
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
# PAPER TRADING
# =========================

def open_trade(symbol, price, strategy):

    global paper_balance

    with lock:

        if symbol in open_positions:
            return

        if paper_balance < TRADE_AMOUNT_USD:
            return

        amount = TRADE_AMOUNT_USD

        quantity = amount / price

        stop = price * 0.99
        target = price * 1.02

        paper_balance -= amount

        open_positions[symbol] = {

            "entry": price,
            "quantity": quantity,
            "amount": amount,
            "target": target,
            "stop": stop,
            "strategy": strategy,
            "time": datetime.utcnow().isoformat()

        }

    send_message(
        f"🧪 PAPER BUY - {strategy}\n\n"
        f"ارز: {symbol.upper()}\n"
        f"قیمت ورود: {price:.8f}\n"
        f"سرمایه: {amount:.2f} USDT\n"
        f"حد سود: {target:.8f}\n"
        f"حد ضرر: {stop:.8f}\n\n"
        "معامله کاملاً آزمایشی است."
    )


def close_trade(symbol, price, reason):

    global paper_balance

    with lock:

        position = open_positions.get(symbol)

        if not position:
            return

        entry = position["entry"]
        quantity = position["quantity"]
        amount = position["amount"]

        # Fee simulation: 0.2% on each side
        entry_fee = amount * 0.002
        exit_value = quantity * price
        exit_fee = exit_value * 0.002

        pnl = (
            exit_value
            - amount
            - entry_fee
            - exit_fee
        )

        paper_balance += amount + pnl

        result = {

            "symbol": symbol,
            "entry": entry,
            "exit": price,
            "pnl": pnl,
            "reason": reason,
            "strategy": position["strategy"],
            "time": datetime.utcnow().isoformat()

        }

        closed_positions.append(result)

        del open_positions[symbol]

    send_message(
        f"📊 PAPER {reason}\n\n"
        f"ارز: {symbol.upper()}\n"
        f"قیمت ورود: {entry:.8f}\n"
        f"قیمت خروج: {price:.8f}\n"
        f"سود/زیان: {pnl:+.4f} USDT\n"
        f"موجودی: {paper_balance:.4f} USDT\n\n"
        "معامله آزمایشی بود."
    )


# =========================
# POSITION MANAGEMENT
# =========================

def manage_positions(symbol, price):

    position = open_positions.get(symbol)

    if not position:
        return

    if price >= position["target"]:

        close_trade(
            symbol,
            price,
            "TAKE PROFIT"
        )

    elif price <= position["stop"]:

        close_trade(
            symbol,
            price,
            "STOP LOSS"
        )


# =========================
# ANALYSIS
# =========================

def analyze(symbol, info):

    try:

        now = int(time.time())
        start = now - (60 * 60 * 50)

        base, quote = symbol.split("-")

        market_symbol = (base + quote).upper()

        response = session.get(
            f"{API}/market/udf/history",
            params={
                "symbol": market_symbol,
                "resolution": "60",
                "from": start,
                "to": now
            },
            headers={
                "Accept": "application/json",
                "User-Agent": "TraderBot/1.0"
            },
            timeout=20
        )

        response.raise_for_status()

        data = response.json()

        if data.get("s") != "ok":
            return

        prices = [
            float(x)
            for x in data.get("c", [])
        ]

        if len(prices) < 30:
            return

        price = float(info.get("latest", 0))

        if price <= 0:
            return

        fast = ema(prices, 9)
        slow = ema(prices, 21)

        rsi = calculate_rsi(prices)

        if fast is None or slow is None or rsi is None:
            return

        change = (
            (prices[-1] - prices[-2])
            / prices[-2]
        ) * 100

        # Manage existing trades first

        manage_positions(symbol, price)

        # FAST STRATEGY

        fast_signal = (
            fast > slow
            and 50 < rsi < 70
            and 0 < change < 3
        )

        # STRONG STRATEGY

        strong_signal = (
            fast > slow
            and prices[-1] > fast
            and 52 < rsi < 65
            and 0.2 < change < 2
        )

        strategy = None

        if strong_signal:

            strategy = "STRONG"

        elif fast_signal:

            strategy = "FAST"

        if not strategy:
            return

        key = (
            f"{symbol}-{strategy}-"
            f"{int(time.time() // 3600)}"
        )

        if key in last_signals:
            return

        last_signals.add(key)

        if len(last_signals) > 1000:
            last_signals.clear()

        open_trade(
            symbol,
            price,
            strategy
        )

    except Exception as e:

        print("Analysis error:", symbol, e)


# =========================
# MARKET SCANNER
# =========================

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


# =========================
# TELEGRAM COMMANDS
# =========================

def telegram_listener():

    offset = None

    while True:

        try:

            response = session.get(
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

                command = msg.get("text", "").strip()

                if chat != CHAT_ID:
                    continue

                if command == "/start":

                    send_message(
                        "🤖 ربات هوشمند نوبیتکس فعال است!\n\n"
                        "FAST و STRONG فعال هستند.\n"
                        "حالت معاملات: آزمایشی"
                    )

                elif command == "/status":

                    send_message(
                        "🟢 ربات فعال است.\n"
                        "استراتژی FAST و STRONG\n"
                        f"بازارهای باز: {len(open_positions)}\n"
                        "معاملات واقعی: غیرفعال"
                    )

                elif command == "/balance":

                    with lock:
                        balance = paper_balance
                        invested = sum(
                            p["amount"]
                            for p in open_positions.values()
                        )

                    send_message(
                        "💰 موجودی آزمایشی\n\n"
                        f"موجودی آزاد: {balance:.4f} USDT\n"
                        f"سرمایه در معاملات: {invested:.4f} USDT\n"
                        f"ارزش اولیه: {INITIAL_BALANCE:.2f} USDT"
                    )

                elif command == "/positions":

                    with lock:
                        positions = dict(open_positions)

                    if not positions:

                        send_message(
                            "هیچ معامله بازی وجود ندارد."
                        )

                    else:

                        text = "📊 معاملات باز:\n\n"

                        for symbol, p in positions.items():

                            text += (
                                f"{symbol.upper()}\n"
                                f"ورود: {p['entry']:.8f}\n"
                                f"حد سود: {p['target']:.8f}\n"
                                f"حد ضرر: {p['stop']:.8f}\n"
                                f"استراتژی: {p['strategy']}\n\n"
                            )

                        send_message(text)

                elif command == "/history":

                    with lock:
                        history = list(closed_positions[-10:])

                    if not history:

                        send_message(
                            "هنوز معامله بسته‌شده‌ای نداریم."
                        )

                    else:

                        text = "📚 آخرین معاملات:\n\n"

                        for p in history:

                            text += (
                                f"{p['symbol'].upper()}\n"
                                f"سود/زیان: {p['pnl']:+.4f} USDT\n"
                                f"دلیل خروج: {p['reason']}\n\n"
                            )

                        send_message(text)

        except Exception as e:

            print("Telegram listener error:", e)

            time.sleep(5)


# =========================
# START BACKGROUND THREADS
# =========================

def start():

    global started

    if started:
        return

    started = True

    if not TOKEN or not CHAT_ID:

        print("Telegram configuration missing")

    threading.Thread(
        target=scanner,
        daemon=True
    ).start()

    if TOKEN and CHAT_ID:

        threading.Thread(
            target=telegram_listener,
            daemon=True
        ).start()

    print("Smart trading bot started!")


start()
