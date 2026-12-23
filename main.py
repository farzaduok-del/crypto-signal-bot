import os
import time
import json
import threading
import requests

from datetime import datetime
from flask import Flask

app = Flask(__name__)

# =====================================
# SETTINGS
# =====================================

PAPER_TRADING = True

INITIAL_BALANCE = 20.0
TRADE_AMOUNT_USD = 2.0
MAX_OPEN_TRADES = 5

ENTRY_FEE_RATE = 0.002
EXIT_FEE_RATE = 0.002

MIN_TAKE_PROFIT = 0.022
MIN_STOP_LOSS = 0.012

MAX_TAKE_PROFIT = 0.08
MAX_STOP_LOSS = 0.04

COOLDOWN_HOURS = 6

API = "https://apiv2.nobitex.ir"

TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")

DATA_FILE = "bot_data.json"

STABLECOINS = {
    "USDC",
    "USDT",
    "BUSD",
    "DAI",
    "TUSD",
    "FDUSD",
    "USDP",
    "USDE",
    "EURC"
}

paper_balance = INITIAL_BALANCE
saved_profit = 0.0

open_positions = {}
closed_positions = []
cooldowns = {}

lock = threading.RLock()

session = requests.Session()

telegram_offset = None
telegram_chat_id = CHAT_ID

started = False


# =====================================
# SAVE / LOAD
# =====================================

def save_state():

    with lock:

        data = {
            "paper_balance": paper_balance,
            "saved_profit": saved_profit,
            "open_positions": open_positions,
            "closed_positions": closed_positions,
            "cooldowns": cooldowns
        }

        temp_file = DATA_FILE + ".tmp"

        try:

            with open(temp_file, "w") as f:

                json.dump(
                    data,
                    f,
                    indent=4
                )

            os.replace(temp_file, DATA_FILE)

        except Exception as e:

            print("Save error:", e)


def load_state():

    global paper_balance
    global saved_profit
    global open_positions
    global closed_positions
    global cooldowns

    if not os.path.exists(DATA_FILE):
        return

    try:

        with open(DATA_FILE, "r") as f:

            data = json.load(f)

        paper_balance = float(
            data.get(
                "paper_balance",
                INITIAL_BALANCE
            )
        )

        saved_profit = float(
            data.get("saved_profit", 0)
        )

        open_positions = data.get(
            "open_positions",
            {}
        )

        closed_positions = data.get(
            "closed_positions",
            []
        )

        cooldowns = data.get(
            "cooldowns",
            {}
        )

        print("Previous state loaded successfully!")

    except Exception as e:

        print("Load state error:", e)


load_state()


# =====================================
# FLASK
# =====================================

@app.route("/")
def home():

    return "Nobitex Smart Bot Running!"


# =====================================
# TELEGRAM
# =====================================

def send_message(message):

    if not TOKEN or not telegram_chat_id:
        print("Telegram settings missing!")
        return

    url = (
        f"https://api.telegram.org/"
        f"bot{TOKEN}/sendMessage"
    )

    try:

        session.post(
            url,
            json={
                "chat_id": telegram_chat_id,
                "text": message
            },
            timeout=15
        ).raise_for_status()

    except Exception as e:

        print("Telegram send error:", e)


def handle_message(message):

    global telegram_chat_id

    text = message.get("text", "").strip()

    chat_id = str(
        message["chat"]["id"]
    )

    print("Telegram command:", text)

    if CHAT_ID and chat_id != str(CHAT_ID):
        return

    telegram_chat_id = chat_id

    command = (
        text.split()[0].split("@")[0]
        if text else ""
    )

    if command == "/start":

        send_message(
            "🤖 ربات هوشمند نوبیتکس فعال است.\n\n"
            "حالت: آزمایشی\n"
            "سرمایه اولیه: 20 USDT\n"
            "مبلغ هر معامله: 2 USDT\n"
            "حداکثر معاملات باز: 5\n\n"
            "استراتژی: EMA + RSI + MACD + Volume\n"
            "حد سود و ضرر: ATR\n"
            "فاصله خرید مجدد: 6 ساعت\n\n"
            "هیچ سفارش واقعی ثبت نمی‌شود.\n\n"
            "/status\n"
            "/help"
        )

    elif command == "/status":

        status_report()

    elif command == "/help":

        send_message(
            "📌 راهنمای ربات\n\n"
            "/start - شروع ربات\n"
            "/status - وضعیت معاملات\n"
            "/help - راهنما\n\n"
            "حالت معاملات: آزمایشی\n"
            "مبلغ هر معامله: 2 USDT"
        )


def telegram_listener():

    global telegram_offset

    if not TOKEN:

        print("Telegram token missing!")
        return

    print("Telegram listener started")

    base_url = (
        f"https://api.telegram.org/bot{TOKEN}"
    )

    try:

        session.get(
            base_url + "/deleteWebhook",
            timeout=15
        )

    except Exception as e:

        print("Delete webhook error:", e)

    while True:

        try:

            params = {
                "timeout": 30
            }

            if telegram_offset is not None:

                params["offset"] = telegram_offset

            response = session.get(
                base_url + "/getUpdates",
                params=params,
                timeout=40
            )

            response.raise_for_status()

            data = response.json()

            for update in data.get("result", []):

                telegram_offset = (
                    update["update_id"] + 1
                )

                message = update.get("message")

                if message:

                    handle_message(message)

        except Exception as e:

            print(
                "Telegram listener error:",
                e
            )

            time.sleep(5)


# =====================================
# MARKET DATA
# =====================================

def get_markets():

    try:

        response = session.get(
            API + "/market/stats",
            timeout=20
        )

        response.raise_for_status()

        data = response.json()

        stats = data.get("stats", {})

        markets = []

        for symbol, info in stats.items():

            symbol = symbol.upper()

            if not symbol.endswith("-USDT"):
                continue

            base_coin = symbol.split("-")[0]

            if base_coin in STABLECOINS:
                continue

            if info.get("isClosed"):
                continue

            markets.append(
                (symbol, info)
            )

        print(
            "Markets found:",
            len(markets)
        )

        return markets

    except Exception as e:

        print("Market error:", e)

        return []


def get_market_data(symbol):

    try:

        now = int(time.time())

        params = {

            "symbol": symbol.replace(
                "-",
                ""
            ).upper(),

            "resolution": "60",

            "from": now - 60 * 60 * 150,

            "to": now

        }

        response = session.get(
            API + "/market/udf/history",
            params=params,
            timeout=20
        )

        response.raise_for_status()

        data = response.json()

        if data.get("s") != "ok":

            return [], [], [], []

        closes = [
            float(x)
            for x in data.get("c", [])
        ]

        highs = [
            float(x)
            for x in data.get("h", [])
        ]

        lows = [
            float(x)
            for x in data.get("l", [])
        ]

        volumes = [
            float(x)
            for x in data.get("v", [])
        ]

        size = min(
            len(closes),
            len(highs),
            len(lows),
            len(volumes)
        )

        return (
            closes[-size:],
            highs[-size:],
            lows[-size:],
            volumes[-size:]
        )

    except Exception as e:

        print(
            "History error:",
            symbol,
            e
        )

        return [], [], [], []


# =====================================
# INDICATORS
# =====================================

def ema(values, period):

    if len(values) < period:
        return None

    multiplier = 2 / (period + 1)

    result = sum(
        values[:period]
    ) / period

    for price in values[period:]:

        result = (
            price * multiplier
            +
            result * (1 - multiplier)
        )

    return result


def ema_series(values, period):

    if len(values) < period:
        return []

    multiplier = 2 / (period + 1)

    result = sum(
        values[:period]
    ) / period

    output = [result]

    for price in values[period:]:

        result = (
            price * multiplier
            +
            result * (1 - multiplier)
        )

        output.append(result)

    return output


def calculate_rsi(prices, period=14):

    if len(prices) < period + 1:
        return None

    gains = []
    losses = []

    for i in range(1, len(prices)):

        change = (
            prices[i] - prices[i - 1]
        )

        gains.append(
            max(change, 0)
        )

        losses.append(
            max(-change, 0)
        )

    avg_gain = (
        sum(gains[:period]) / period
    )

    avg_loss = (
        sum(losses[:period]) / period
    )

    for i in range(period, len(gains)):

        avg_gain = (
            avg_gain * (period - 1)
            + gains[i]
        ) / period

        avg_loss = (
            avg_loss * (period - 1)
            + losses[i]
        ) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss

    return (
        100 - (100 / (1 + rs))
    )


def calculate_macd(prices):

    fast = ema_series(
        prices,
        12
    )

    slow = ema_series(
        prices,
        26
    )

    if not fast or not slow:
        return None, None, None

    macd_values = []

    for i in range(len(slow)):

        macd_values.append(
            fast[i + 14] - slow[i]
        )

    if len(macd_values) < 9:

        return None, None, None

    signal_values = ema_series(
        macd_values,
        9
    )

    if not signal_values:

        return None, None, None

    macd_value = macd_values[-1]

    signal_value = signal_values[-1]

    histogram = (
        macd_value - signal_value
    )

    return (
        macd_value,
        signal_value,
        histogram
    )


def calculate_atr(
    highs,
    lows,
    closes,
    period=14
):

    if len(closes) < period + 1:
        return None

    true_ranges = []

    for i in range(1, len(closes)):

        high = highs[i]
        low = lows[i]
        previous_close = closes[i - 1]

        tr = max(
            high - low,
            abs(high - previous_close),
            abs(low - previous_close)
        )

        true_ranges.append(tr)

    if len(true_ranges) < period:
        return None

    atr = sum(
        true_ranges[:period]
    ) / period

    for tr in true_ranges[period:]:

        atr = (
            atr * (period - 1) + tr
        ) / period

    return atr


def check_volume(volumes):

    if len(volumes) < 21:
        return False

    average = sum(
        volumes[-21:-1]
    ) / 20

    if average <= 0:
        return False

    return volumes[-1] > average * 1.1


# =====================================
# OPEN TRADE
# =====================================

def open_trade(symbol, price, strategy, atr):

    global paper_balance

    if not PAPER_TRADING:
        return

    if price <= 0 or atr is None:
        return

    with lock:

        if symbol in open_positions:
            return

        if len(open_positions) >= MAX_OPEN_TRADES:
            return

        # Check cooldown

        last_exit = cooldowns.get(
            symbol,
            0
        )

        cooldown_seconds = (
            COOLDOWN_HOURS * 3600
        )

        if time.time() - last_exit < cooldown_seconds:

            return

        amount = TRADE_AMOUNT_USD

        entry_fee = (
            amount * ENTRY_FEE_RATE
        )

        total_cost = (
            amount + entry_fee
        )

        if paper_balance < total_cost:
            return

        quantity = amount / price

        # ATR-based targets

        tp_percent = max(
            MIN_TAKE_PROFIT,
            (atr * 2.2) / price
        )

        sl_percent = max(
            MIN_STOP_LOSS,
            (atr * 1.5) / price
        )

        tp_percent = min(
            tp_percent,
            MAX_TAKE_PROFIT
        )

        sl_percent = min(
            sl_percent,
            MAX_STOP_LOSS
        )

        target = (
            price * (1 + tp_percent)
        )

        stop = (
            price * (1 - sl_percent)
        )

        paper_balance -= total_cost

        open_positions[symbol] = {

            "entry": price,

            "quantity": quantity,

            "amount": amount,

            "entry_fee": entry_fee,

            "target": target,

            "stop": stop,

            "strategy": strategy,

            "time": datetime.utcnow().isoformat()

        }

        save_state()

    send_message(

        "🟢 PAPER BUY\n\n"

        f"ارز: {symbol}\n"

        f"قیمت ورود: {price:.8f}\n"

        f"مبلغ: {amount:.2f} USDT\n"

        f"حد سود: {target:.8f}\n"

        f"حد ضرر: {stop:.8f}\n"

        f"درصد حد سود: {tp_percent * 100:.2f}%\n"

        f"درصد حد ضرر: {sl_percent * 100:.2f}%\n\n"

        "استراتژی: EMA + RSI + MACD + Volume\n\n"

        "معامله آزمایشی است."
    )


# =====================================
# CLOSE TRADE
# =====================================

def close_trade(symbol, price, reason):

    global paper_balance
    global saved_profit

    if not PAPER_TRADING:
        return

    if price <= 0:
        return

    with lock:

        position = open_positions.get(
            symbol
        )

        if not position:
            return

        amount = position["amount"]

        quantity = position["quantity"]

        exit_value = (
            quantity * price
        )

        exit_fee = (
            exit_value * EXIT_FEE_RATE
        )

        pnl = (
            exit_value
            - amount
            - position["entry_fee"]
            - exit_fee
        )

        paper_balance += (
            exit_value - exit_fee
        )

        if pnl > 0:

            saved_profit += pnl

        closed_positions.append({

            "symbol": symbol,

            "entry": position["entry"],

            "exit": price,

            "pnl": pnl,

            "reason": reason,

            "time": datetime.utcnow().isoformat()

        })

        cooldowns[symbol] = time.time()

        del open_positions[symbol]

        save_state()

        current_balance = paper_balance

        current_profit = saved_profit

    send_message(

        "🔴 PAPER SELL\n\n"

        f"ارز: {symbol}\n"

        f"قیمت خروج: {price:.8f}\n"

        f"نتیجه خالص: {pnl:.4f} USDT\n"

        f"سود معاملات برنده: {current_profit:.4f} USDT\n"

        f"موجودی آزاد: {current_balance:.4f} USDT\n"

        f"دلیل: {reason}\n\n"

        "معامله آزمایشی بسته شد."
    )


# =====================================
# ANALYZE
# =====================================

def analyze(symbol, market_info=None):

    try:

        # Get current market price

        price = 0

        if market_info:

            price = float(
                market_info.get("latest")
                or market_info.get("lastTradePrice")
                or 0
            )

        # Get open position

        with lock:

            position = open_positions.get(
                symbol
            )

            if position:
                position = dict(position)

        # Get historical candles

        prices, highs, lows, volumes = (
            get_market_data(symbol)
        )

        if price <= 0 and prices:

            price = prices[-1]

        if price <= 0:
            return

        # =================================
        # MANAGE OPEN POSITION
        # =================================

        if position:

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

        # =================================
        # NEW TRADE FILTERS
        # =================================

        if len(prices) < 110:
            return

        if (
            len(highs) != len(prices)
            or len(lows) != len(prices)
            or len(volumes) != len(prices)
        ):
            return

        # EMA indicators

        ema20 = ema(
            prices,
            20
        )

        ema50 = ema(
            prices,
            50
        )

        ema100 = ema(
            prices,
            100
        )

        if (
            ema20 is None
            or ema50 is None
            or ema100 is None
        ):
            return

        # RSI

        rsi = calculate_rsi(
            prices,
            14
        )

        if rsi is None:
            return

        # MACD

        macd, signal, histogram = (
            calculate_macd(prices)
        )

        if (
            macd is None
            or signal is None
            or histogram is None
        ):
            return

        # ATR

        atr = calculate_atr(
            highs,
            lows,
            prices,
            14
        )

        if atr is None or atr <= 0:
            return

        # Volume

        volume_ok = check_volume(
            volumes
        )

        # =================================
        # TREND FILTER
        # =================================

        bullish_trend = (

            ema20 > ema50

            and ema50 > ema100

            and price > ema20

        )

        # =================================
        # RSI FILTER
        # =================================

        rsi_ok = (
            52 <= rsi <= 68
        )

        # =================================
        # MACD FILTER
        # =================================

        macd_ok = (

            macd > signal

            and histogram > 0

        )

        # =================================
        # FINAL BUY SIGNAL
        # =================================

        if (

            bullish_trend

            and rsi_ok

            and macd_ok

            and volume_ok

        ):

            strategy = (
                "EMA20/50/100 + RSI + MACD + Volume + ATR"
            )

            print(
                "BUY SIGNAL:",
                symbol,
                "RSI:",
                round(rsi, 2)
            )

            open_trade(
                symbol,
                price,
                strategy,
                atr
            )

    except Exception as e:

        print(
            "Analyze error:",
            symbol,
            e
        )


# =====================================
# STATUS
# =====================================

def status_report():

    markets = get_markets()

    market_prices = {}

    for symbol, info in markets:

        try:

            price = float(
                info.get("latest")
                or info.get("lastTradePrice")
                or 0
            )

            if price > 0:

                market_prices[symbol] = price

        except Exception:
            pass

    with lock:

        balance = paper_balance

        positions = dict(
            open_positions
        )

        closed = list(
            closed_positions
        )

        profit = saved_profit

    total_pnl = sum(

        float(
            item.get("pnl", 0)
        )

        for item in closed

    )

    wins = sum(

        1 for item in closed

        if float(
            item.get("pnl", 0)
        ) > 0

    )

    losses = sum(

        1 for item in closed

        if float(
            item.get("pnl", 0)
        ) < 0

    )

    floating_pnl = 0.0

    report = (

        "📊 وضعیت ربات\n\n"

        f"موجودی آزاد: {balance:.2f} USDT\n"

        f"معاملات باز: {len(positions)}\n"

        f"معاملات بسته: {len(closed)}\n"

        f"سود معاملات برنده: {profit:.4f} USDT\n"

        f"سود/زیان خالص بسته‌شده: {total_pnl:.4f} USDT\n"

        f"معاملات سودده: {wins}\n"

        f"معاملات زیان‌ده: {losses}\n"

        "حالت: آزمایشی\n"

    )

    if positions:

        report += (
            "\n📌 جزئیات معاملات باز:\n"
        )

        for symbol, position in positions.items():

            current = market_prices.get(
                symbol
            )

            report += (

                f"\nارز: {symbol}\n"

                f"قیمت ورود: {position['entry']:.8f}\n"

                f"حد سود: {position['target']:.8f}\n"

                f"حد ضرر: {position['stop']:.8f}\n"

            )

            if current:

                quantity = position["quantity"]

                exit_value = quantity * current

                exit_fee = (
                    exit_value * EXIT_FEE_RATE
                )

                estimated_pnl = (

                    exit_value

                    - position["amount"]

                    - position["entry_fee"]

                    - exit_fee

                )

                floating_pnl += estimated_pnl

                report += (

                    f"قیمت فعلی: {current:.8f}\n"

                    f"سود/زیان شناور: {estimated_pnl:.4f} USDT\n"

                )

    report += (

        f"\nسود/زیان معاملات باز: {floating_pnl:.4f} USDT\n"

        f"نتیجه کل تقریبی: {total_pnl + floating_pnl:.4f} USDT\n"

    )

    send_message(report)


# =====================================
# TRADING LOOP
# =====================================

def trading_loop():

    print("Smart trading bot started!")

    while True:

        try:

            markets = get_markets()

            for symbol, info in markets:

                try:

                    analyze(
                        symbol,
                        info
                    )

                    time.sleep(0.25)

                except Exception as e:

                    print(
                        "Symbol error:",
                        symbol,
                        e
                    )

        except Exception as e:

            print(
                "Trading error:",
                e
            )

        time.sleep(180)


# =====================================
# START BACKGROUND
# =====================================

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
