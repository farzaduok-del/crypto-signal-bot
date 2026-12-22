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

TAKE_PROFIT = 0.02
STOP_LOSS = 0.01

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

def send_message(message):

    global telegram_chat_id

    if not TOKEN:

        print("TELEGRAM_TOKEN missing")

        return

    if not telegram_chat_id:

        print("CHAT_ID missing")

        return

    try:

        response = session.post(

            f"https://api.telegram.org/bot{TOKEN}/sendMessage",

            json={
                "chat_id": telegram_chat_id,
                "text": message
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
            "مبلغ هر معامله: 2 USDT\n"
            "حداکثر معاملات باز: 5\n\n"

            "استراتژی:\n"
            "EMA + RSI + MACD + Volume\n\n"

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

                info = market_data.get(
                    symbol.upper(), {}
                )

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

            response.raise_for_status()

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

    if signal is None:

        return None

    histogram = macd - signal

    return macd, signal, histogram


# =========================
# VOLUME ANALYSIS
# =========================

def check_volume(volumes):

    if len(volumes) < 21:

        return False

    average_volume = sum(volumes[-21:-1]) / 20

    current_volume = volumes[-1]

    if average_volume <= 0:

        return False

    return current_volume > average_volume


# =========================
# OPEN TRADE
# =========================

def open_trade(symbol, price, strategy):

    global paper_balance

    if not PAPER_TRADING:

        return

    with lock:

        if symbol in open_positions:

            return

        if len(open_positions) >= MAX_OPEN_TRADES:

            return

        amount = TRADE_AMOUNT_USD

        entry_fee = amount * ENTRY_FEE_RATE

        total_cost = amount + entry_fee

        if paper_balance < total_cost:

            print("Insufficient paper balance")

            return

        if price <= 0:

            return

        quantity = amount / price

        paper_balance -= total_cost

        open_positions[symbol] = {

            "entry": price,

            "quantity": quantity,

            "amount": amount,

            "entry_fee": entry_fee,

            "target": price * (1 + TAKE_PROFIT),

            "stop": price * (1 - STOP_LOSS),

            "strategy": strategy,

            "time": datetime.utcnow().isoformat()

        }

        save_state()

    send_message(

        "🟢 PAPER BUY\n\n"

        f"ارز: {symbol}\n"

        f"قیمت ورود: {price:.8f}\n"

        f"مبلغ: {amount:.2f} USDT\n"

        f"کارمزد خرید: {entry_fee:.4f} USDT\n"

        f"حد سود: {price * (1 + TAKE_PROFIT):.8f}\n"

        f"حد ضرر: {price * (1 - STOP_LOSS):.8f}\n\n"

        f"استراتژی: {strategy}\n\n"

        "معامله کاملاً آزمایشی است."

    )


# =========================
# CLOSE TRADE
# =========================

def close_trade(symbol, price, reason):

    global paper_balance

    global saved_profit

    if not PAPER_TRADING:

        return

    with lock:

        if symbol not in open_positions:

            return

        position = open_positions[symbol]

        amount = position["amount"]

        quantity = position["quantity"]

        entry_fee = position["entry_fee"]

        exit_value = quantity * price

        exit_fee = exit_value * EXIT_FEE_RATE

        pnl = (

            exit_value

            - amount

            - entry_fee

            - exit_fee

        )

        paper_balance += exit_value - exit_fee

        if pnl > 0:

            saved_profit += pnl

        closed_positions.append({

            "symbol": symbol,

            "entry": position["entry"],

            "exit": price,

            "amount": amount,

            "pnl": pnl,

            "reason": reason,

            "time": datetime.utcnow().isoformat()

        })

        del open_positions[symbol]

        save_state()

        balance = paper_balance

        profit = saved_profit

    send_message(

        "🔴 PAPER SELL\n\n"

        f"ارز: {symbol}\n"

        f"قیمت خروج: {price:.8f}\n"

        f"نتیجه: {pnl:.4f} USDT\n"

        f"سود ذخیره‌شده: {profit:.4f} USDT\n"

        f"موجودی آزاد: {balance:.4f} USDT\n"

        f"دلیل: {reason}\n\n"

        "معامله آزمایشی بسته شد."

    )


# =========================
# ANALYZE
# =========================

def analyze(symbol):

    prices, volumes = get_market_data(symbol)

    if len(prices) < 35:

        return

    price = prices[-1]

    if price <= 0:

        return

    fast = ema(prices, 9)

    slow = ema(prices, 21)

    rsi = calculate_rsi(prices)

    macd_data = calculate_macd(prices)

    if fast is None or slow is None:

        return

    if rsi is None or macd_data is None:

        return

    macd, signal, histogram = macd_data

    # =====================
    # MANAGE OPEN POSITION
    # =====================

    with lock:

        position_exists = symbol in open_positions

        position = open_positions.get(symbol)

    if position_exists:

        if price >= position["target"]:

            close_trade(

                symbol,

                price,

                "Take Profit"

            )

            return

        if price <= position["stop"]:

            close_trade(

                symbol,

                price,

                "Stop Loss"

            )

            return

        return

    # =====================
    # VOLUME CONFIRMATION
    # =====================

    volume_ok = check_volume(volumes)

    # =====================
    # BUY SIGNAL
    # =====================

    if (

        fast > slow

        and 40 < rsi < 65

        and macd > signal

        and histogram > 0

        and volume_ok

    ):

        open_trade(

            symbol,

            price,

            "EMA + RSI + MACD + Volume"

        )


# =========================
# TRADING LOOP
# =========================

def trading_loop():

    print("Smart trading bot started!")

    while True:

        try:

            markets = get_markets()

            print("Markets found:", len(markets))

            for symbol, info in markets:

                try:

                    analyze(symbol)

                except Exception as e:

                    print(

                        "Analyze error:",

                        symbol,

                        e

                    )

                time.sleep(0.25)

        except Exception as e:

            print("Trading error:", e)

        time.sleep(180)


# =========================
# BACKGROUND START
# =========================

def start_background():

    global started

    with lock:

        if started:

            return

        started = True

    print("Starting background services...")

    telegram_thread = threading.Thread(

        target=telegram_listener,

        daemon=True

    )

    trading_thread = threading.Thread(

        target=trading_loop,

        daemon=True

    )

    telegram_thread.start()

    trading_thread.start()


# =========================
# START BOT
# =========================

start_background()
