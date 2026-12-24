import os
import time
import json
import threading
import requests

from datetime import datetime
from collections import Counter
from statistics import median
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from flask import Flask

app = Flask(__name__)

# =====================================
# SETTINGS - PAPER TRADING ONLY
# =====================================

PAPER_TRADING = True
INITIAL_BALANCE = 50.0
TRADE_AMOUNT_USD = 10.0
MAX_OPEN_TRADES = 4

ENTRY_FEE_RATE = 0.002
EXIT_FEE_RATE = 0.002

MIN_TAKE_PROFIT = 0.022
MIN_STOP_LOSS = 0.012
MAX_TAKE_PROFIT = 0.08
MAX_STOP_LOSS = 0.04

COOLDOWN_HOURS = 6
SCAN_INTERVAL_SECONDS = 180
HISTORY_TIMEOUT = 15
MIN_CANDLES = 110

API = "https://apiv2.nobitex.ir"
TOKEN = os.getenv("TELEGRAM_TOKEN")
CHAT_ID = os.getenv("CHAT_ID")
DATA_FILE = "bot_data.json"

# Arbitrage monitor: public market data only; it NEVER places orders.
ARB_ENABLED = True
ARB_SCAN_INTERVAL_SECONDS = 900
ARB_BUDGET_USDT = 2.0
ARB_FEE_RATE = 0.002  # conservative placeholder per side; replace with actual account fees
ARB_MIN_NET_PROFIT_PERCENT = 0.5
ARB_MAX_BOOK_SPREAD = 0.05
ARB_MAX_REFERENCE_DEVIATION = 0.05
ARB_MAX_CROSS_VENUE_AGE_SECONDS = 45
ARB_REQUEST_TIMEOUT = 12
ARB_REQUEST_DELAY = 0.10
# Arbitrage allowlist: prioritize assets with native networks that are often
# cheaper to transfer. This is NOT a guarantee of low fees or availability:
# verify the identical network, withdrawal fee, minimum withdrawal and deposit
# status on both exchanges before treating any opportunity as executable.
# Exclusions apply ONLY to arbitrage scanning; Nobitex paper-trading logic stays unchanged.
ARB_COINS = {
    "XRP", "XLM", "LTC", "BCH", "BNB", "SOL", "TRX", "AVAX", "ADA"
}

STABLECOINS = {
    "USDC", "USDT", "BUSD", "DAI", "TUSD",
    "FDUSD", "USDP", "USDE", "EURC"
}

paper_balance = INITIAL_BALANCE
saved_profit = 0.0
open_positions = {}
closed_positions = []
cooldowns = {}

capital_migration_v1 = False

lock = threading.RLock()
start_lock = threading.Lock()
started = False
telegram_offset = None
telegram_chat_id = CHAT_ID

# Separate sessions: Telegram and Nobitex must not share a session.
market_session = requests.Session()
telegram_session = requests.Session()

retry = Retry(
    total=2,
    connect=2,
    read=2,
    backoff_factor=0.5,
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET"]
)
adapter = HTTPAdapter(max_retries=retry, pool_connections=20, pool_maxsize=20)
market_session.mount("https://", adapter)

# Diagnostic counters are reset and printed once per complete scan.
diagnostic = Counter()
diagnostic_lock = threading.Lock()

arb_lock = threading.Lock()
last_arb_report = "هنوز گزارش آربیتراژ تهیه نشده است."
last_arb_scan_time = None
arb_scan_running = False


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
            "cooldowns": cooldowns,
            "capital_migration_v1": capital_migration_v1
        }

        temp_file = DATA_FILE + ".tmp"

        try:
            with open(temp_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)

            os.replace(temp_file, DATA_FILE)

        except Exception as e:
            print("Save error:", type(e).__name__)


def load_state():
    global paper_balance, saved_profit
    global open_positions, closed_positions, cooldowns
    global capital_migration_v1

    if not os.path.exists(DATA_FILE):
        capital_migration_v1 = True
        save_state()
        print("No saved state; starting with 50 USDT paper balance.")
        return

    try:
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)

        paper_balance = float(data.get("paper_balance", INITIAL_BALANCE))
        saved_profit = float(data.get("saved_profit", 0))
        open_positions = data.get("open_positions", {})
        closed_positions = data.get("closed_positions", [])
        cooldowns = data.get("cooldowns", {})
        capital_migration_v1 = bool(data.get("capital_migration_v1", False))

        if not capital_migration_v1:
            paper_balance += 30.0
            capital_migration_v1 = True
            save_state()
            print("One-time paper balance migration: +30 USDT.")

        print(
            "Previous state loaded:",
            "balance=", round(paper_balance, 4),
            "open=", len(open_positions),
            "closed=", len(closed_positions)
        )

    except Exception as e:
        print("Load state error:", type(e).__name__)

load_state()

# =====================================
# FLASK
# =====================================

@app.route("/")
def home():
    return "Nobitex Smart Bot + Read-only Arbitrage Monitor Running!"


# =====================================
# TELEGRAM
# =====================================

def send_message(message):
    if not TOKEN or not telegram_chat_id:
        print("Telegram settings missing (token/chat id).")
        return

    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"

    try:
        response = telegram_session.post(
            url,
            json={"chat_id": telegram_chat_id, "text": message},
            timeout=15
        )
        response.raise_for_status()
    except Exception as e:
        # Do not print the request URL: it contains the secret bot token.
        print("Telegram send error:", type(e).__name__)


def handle_message(message):
    global telegram_chat_id

    text = message.get("text", "").strip()
    chat_id = str(message.get("chat", {}).get("id", ""))

    if not chat_id:
        return

    print("Telegram command:", text.split()[0] if text else "(empty)")

    if CHAT_ID and chat_id != str(CHAT_ID):
        return

    telegram_chat_id = chat_id
    command = text.split()[0].split("@")[0] if text else ""

    if command == "/start":
        send_message(
            "🤖 ربات هوشمند نوبیتکس فعال است.\n\n"
            "حالت: آزمایشی\n"
            "سرمایه حساب آزمایشی: 50 USDT\n"
            "مبلغ هر معامله جدید: 10 USDT\n"
            "حداکثر معاملات باز جدید: 4\n\n"
            "استراتژی: EMA + RSI + MACD + Volume\n"
            "حد سود و ضرر: ATR\n"
            "فاصله خرید مجدد: 6 ساعت\n\n"
            "هیچ سفارش واقعی ثبت نمی‌شود.\n\n"
            "/status\n/diagnostic\n/arb\n/help"
        )
    elif command == "/status":
        status_report()
    elif command == "/diagnostic":
        diagnostic_report()
    elif command in ("/arb", "/arbstatus"):
        with arb_lock:
            report = last_arb_report
            scanned_at = last_arb_scan_time
        suffix = f"\n\nآخرین بررسی: {scanned_at}" if scanned_at else ""
        send_message(report + suffix)
    elif command == "/help":
        send_message(
            "📌 راهنمای ربات\n\n"
            "/start - شروع ربات\n"
            "/status - وضعیت معاملات\n"
            "/diagnostic - گزارش علت رد سیگنال‌ها\n"
            "/arb - آخرین گزارش آربیتراژ\n"
            "/help - راهنما\n\n"
            "حالت معاملات: آزمایشی\n"
            "سرمایه حساب آزمایشی: 50 USDT\n"
            "مبلغ هر معامله جدید: 10 USDT\n"
            "حداکثر معاملات باز جدید: 4"
        )


def telegram_listener():
    global telegram_offset

    if not TOKEN:
        print("Telegram token missing!")
        return

    print("Telegram listener started")
    base_url = f"https://api.telegram.org/bot{TOKEN}"

    try:
        telegram_session.get(base_url + "/deleteWebhook", timeout=15)
    except Exception as e:
        print("Delete webhook error:", type(e).__name__)

    while True:
        try:
            params = {"timeout": 30}
            if telegram_offset is not None:
                params["offset"] = telegram_offset

            response = telegram_session.get(
                base_url + "/getUpdates",
                params=params,
                timeout=40
            )

            if response.status_code == 409:
                # A second poller is active. Stop this listener rather than
                # repeatedly fighting the other process.
                print("Telegram polling conflict (409): another poller is active.")
                return

            response.raise_for_status()
            data = response.json()

            for update in data.get("result", []):
                telegram_offset = update["update_id"] + 1
                message = update.get("message")
                if message:
                    handle_message(message)

        except requests.RequestException as e:
            print("Telegram listener network error:", type(e).__name__)
            time.sleep(8)
        except Exception as e:
            print("Telegram listener error:", type(e).__name__)
            time.sleep(8)


# =====================================
# MARKET DATA
# =====================================

def get_markets():
    try:
        response = market_session.get(API + "/market/stats", timeout=20)
        response.raise_for_status()
        data = response.json()
        stats = data.get("stats", {})
        markets = []

        for symbol, info in stats.items():
            symbol = symbol.upper()
            if not symbol.endswith("-USDT"):
                continue
            base_coin = symbol.split("-")[0]
            if base_coin in STABLECOINS or info.get("isClosed"):
                continue
            markets.append((symbol, info))

        print("Markets found:", len(markets))
        return markets

    except Exception as e:
        print("Market error:", type(e).__name__)
        return []


def get_market_data(symbol):
    try:
        now = int(time.time())
        params = {
            "symbol": symbol.replace("-", "").upper(),
            "resolution": "60",
            "from": now - 60 * 60 * 150,
            "to": now
        }

        response = market_session.get(
            API + "/market/udf/history",
            params=params,
            timeout=HISTORY_TIMEOUT
        )
        response.raise_for_status()
        data = response.json()

        if data.get("s") != "ok":
            return [], [], [], []

        closes = [float(x) for x in data.get("c", [])]
        highs = [float(x) for x in data.get("h", [])]
        lows = [float(x) for x in data.get("l", [])]
        volumes = [float(x) for x in data.get("v", [])]

        # Align all arrays to the same non-zero length.
        size = min(len(closes), len(highs), len(lows), len(volumes))
        if size <= 0:
            return [], [], [], []

        return (
            closes[-size:],
            highs[-size:],
            lows[-size:],
            volumes[-size:]
        )

    except Exception as e:
        with diagnostic_lock:
            diagnostic["history_error"] += 1
        print("History error:", symbol, type(e).__name__)
        return [], [], [], []


# =====================================
# INDICATORS
# =====================================

def ema(values, period):
    if len(values) < period:
        return None
    multiplier = 2 / (period + 1)
    result = sum(values[:period]) / period
    for value in values[period:]:
        result = value * multiplier + result * (1 - multiplier)
    return result


def ema_series(values, period):
    if len(values) < period:
        return []
    multiplier = 2 / (period + 1)
    result = sum(values[:period]) / period
    output = [result]
    for value in values[period:]:
        result = value * multiplier + result * (1 - multiplier)
        output.append(result)
    return output


def calculate_rsi(prices, period=14):
    if len(prices) < period + 1:
        return None

    gains, losses = [], []
    for i in range(1, len(prices)):
        change = prices[i] - prices[i - 1]
        gains.append(max(change, 0))
        losses.append(max(-change, 0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period

    if avg_loss == 0:
        return 100.0
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))


def calculate_macd(prices):
    fast = ema_series(prices, 12)
    slow = ema_series(prices, 26)
    if not fast or not slow:
        return None, None, None

    # Align EMA12 and EMA26 at the same candle.
    macd_values = [
        fast[i + 14] - slow[i]
        for i in range(len(slow))
        if i + 14 < len(fast)
    ]
    if len(macd_values) < 9:
        return None, None, None

    signal_values = ema_series(macd_values, 9)
    if not signal_values:
        return None, None, None

    macd_value = macd_values[-1]
    signal_value = signal_values[-1]
    return macd_value, signal_value, macd_value - signal_value


def calculate_atr(highs, lows, closes, period=14):
    if len(closes) < period + 1:
        return None

    true_ranges = []
    for i in range(1, len(closes)):
        previous_close = closes[i - 1]
        true_ranges.append(max(
            highs[i] - lows[i],
            abs(highs[i] - previous_close),
            abs(lows[i] - previous_close)
        ))

    if len(true_ranges) < period:
        return None

    atr = sum(true_ranges[:period]) / period
    for tr in true_ranges[period:]:
        atr = (atr * (period - 1) + tr) / period
    return atr


def check_volume(volumes):
    if len(volumes) < 21:
        return False
    average = sum(volumes[-21:-1]) / 20
    if average <= 0:
        return False
    return volumes[-1] > average * 1.1


def count_reason(reason):
    with diagnostic_lock:
        diagnostic[reason] += 1


# =====================================
# OPEN / CLOSE PAPER TRADES
# =====================================

def open_trade(symbol, price, strategy, atr):
    global paper_balance

    if not PAPER_TRADING or price <= 0 or atr is None:
        return

    with lock:
        if symbol in open_positions:
            return
        if len(open_positions) >= MAX_OPEN_TRADES:
            return

        last_exit = cooldowns.get(symbol, 0)
        if time.time() - last_exit < COOLDOWN_HOURS * 3600:
            count_reason("cooldown")
            return

        amount = TRADE_AMOUNT_USD
        entry_fee = amount * ENTRY_FEE_RATE
        total_cost = amount + entry_fee

        if paper_balance < total_cost:
            count_reason("insufficient_balance")
            return

        quantity = amount / price

        tp_percent = max(MIN_TAKE_PROFIT, (atr * 2.2) / price)
        sl_percent = max(MIN_STOP_LOSS, (atr * 1.5) / price)
        tp_percent = min(tp_percent, MAX_TAKE_PROFIT)
        sl_percent = min(sl_percent, MAX_STOP_LOSS)

        target = price * (1 + tp_percent)
        stop = price * (1 - sl_percent)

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
        "استراتژی: EMA + RSI + MACD + Volume\n"
        "معامله آزمایشی است."
    )


def close_trade(symbol, price, reason):
    global paper_balance, saved_profit

    if not PAPER_TRADING or price <= 0:
        return

    with lock:
        position = open_positions.get(symbol)
        if not position:
            return

        amount = position["amount"]
        quantity = position["quantity"]
        exit_value = quantity * price
        exit_fee = exit_value * EXIT_FEE_RATE
        pnl = exit_value - amount - position["entry_fee"] - exit_fee

        paper_balance += exit_value - exit_fee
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
# ANALYZE + DIAGNOSTICS
# =====================================

def analyze(symbol, market_info=None):
    try:
        price = 0.0
        if market_info:
            price = float(
                market_info.get("latest")
                or market_info.get("lastTradePrice")
                or 0
            )

        with lock:
            position = open_positions.get(symbol)
            if position:
                position = dict(position)

        # Open positions only need current price; don't fetch 150 candles.
        if position:
            if price <= 0:
                prices, _, _, _ = get_market_data(symbol)
                if prices:
                    price = prices[-1]
            if price <= 0:
                count_reason("open_position_no_price")
                return
            if price >= position["target"]:
                close_trade(symbol, price, "Take Profit")
            elif price <= position["stop"]:
                close_trade(symbol, price, "Stop Loss")
            return

        if price <= 0:
            count_reason("no_current_price")
            return

        prices, highs, lows, volumes = get_market_data(symbol)

        if len(prices) < MIN_CANDLES:
            count_reason("not_enough_candles")
            return

        if not (
            len(highs) == len(prices)
            and len(lows) == len(prices)
            and len(volumes) == len(prices)
        ):
            count_reason("candle_arrays_mismatch")
            return

        ema20 = ema(prices, 20)
        ema50 = ema(prices, 50)
        ema100 = ema(prices, 100)
        if ema20 is None or ema50 is None or ema100 is None:
            count_reason("ema_unavailable")
            return

        rsi = calculate_rsi(prices, 14)
        if rsi is None:
            count_reason("rsi_unavailable")
            return

        macd, signal, histogram = calculate_macd(prices)
        if macd is None or signal is None or histogram is None:
            count_reason("macd_unavailable")
            return

        atr = calculate_atr(highs, lows, prices, 14)
        if atr is None or atr <= 0:
            count_reason("atr_unavailable")
            return

        bullish_trend = ema20 > ema50 and ema50 > ema100 and price > ema20
        rsi_ok = 52 <= rsi <= 68
        macd_ok = macd > signal and histogram > 0
        volume_ok = check_volume(volumes)

        # Count each filter separately, so we can see the bottleneck.
        if bullish_trend:
            count_reason("ema_pass")
        else:
            count_reason("ema_reject")

        if rsi_ok:
            count_reason("rsi_pass")
        else:
            count_reason("rsi_reject")

        if macd_ok:
            count_reason("macd_pass")
        else:
            count_reason("macd_reject")

        if volume_ok:
            count_reason("volume_pass")
        else:
            count_reason("volume_reject")

        if bullish_trend and rsi_ok and macd_ok and volume_ok:
            strategy = "EMA20/50/100 + RSI + MACD + Volume + ATR"
            print("BUY SIGNAL:", symbol, "RSI:", round(rsi, 2))
            open_trade(symbol, price, strategy, atr)

    except Exception as e:
        count_reason("analyze_error")
        print("Analyze error:", symbol, type(e).__name__)


def diagnostic_report():
    with diagnostic_lock:
        snapshot = dict(diagnostic)

    labels = [
        ("ema_pass", "عبور از فیلتر EMA"),
        ("ema_reject", "رد شدن در EMA"),
        ("rsi_pass", "عبور از فیلتر RSI"),
        ("rsi_reject", "رد شدن در RSI"),
        ("macd_pass", "عبور از فیلتر MACD"),
        ("macd_reject", "رد شدن در MACD"),
        ("volume_pass", "عبور از فیلتر حجم"),
        ("volume_reject", "رد شدن در حجم"),
        ("not_enough_candles", "کندل ناکافی"),
        ("history_error", "خطای دریافت تاریخچه"),
        ("no_current_price", "قیمت فعلی نامعتبر"),
        ("atr_unavailable", "ATR نامعتبر"),
        ("cooldown", "محدودیت خرید مجدد"),
        ("insufficient_balance", "موجودی ناکافی"),
        ("analyze_error", "خطای تحلیل")
    ]

    report = "🔎 گزارش تشخیصی ربات\n\n"
    report += "این شمارنده‌ها از آخرین شروع سرویس جمع شده‌اند:\n\n"

    for key, title in labels:
        report += f"{title}: {snapshot.get(key, 0)}\n"

    report += (
        "\nشرایط ورود فعلی: EMA + RSI 52 تا 68 + MACD مثبت + حجم بالاتر از میانگین.\n"
        "این گزارش فقط علت رد سیگنال‌ها را نشان می‌دهد و تضمین سود نیست."
    )
    send_message(report)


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
        positions = dict(open_positions)
        closed = list(closed_positions)
        profit = saved_profit

    total_pnl = sum(float(item.get("pnl", 0)) for item in closed)
    wins = sum(1 for item in closed if float(item.get("pnl", 0)) > 0)
    losses = sum(1 for item in closed if float(item.get("pnl", 0)) < 0)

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
        report += "\n📌 جزئیات معاملات باز:\n"
        for symbol, position in positions.items():
            current = market_prices.get(symbol)
            report += (
                f"\nارز: {symbol}\n"
                f"قیمت ورود: {position['entry']:.8f}\n"
                f"حد سود: {position['target']:.8f}\n"
                f"حد ضرر: {position['stop']:.8f}\n"
            )

            if current:
                quantity = position["quantity"]
                exit_value = quantity * current
                exit_fee = exit_value * EXIT_FEE_RATE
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
# ARBITRAGE MONITOR (READ-ONLY)
# =====================================

def arb_get_json(url):
    response = market_session.get(url, timeout=ARB_REQUEST_TIMEOUT)
    response.raise_for_status()
    return response.json()


def arb_parse_levels(book, side):
    raw = book.get(side, []) if isinstance(book, dict) else []
    levels = []
    for item in raw:
        try:
            if isinstance(item, dict):
                price = float(item.get("price"))
                amount = float(item.get("amount", item.get("quantity", item.get("volume"))))
            else:
                price, amount = float(item[0]), float(item[1])
            if price > 0 and amount > 0:
                levels.append((price, amount))
        except (ValueError, TypeError, KeyError, IndexError):
            continue
    return levels


def arb_normalize_book(raw_book):
    asks = arb_parse_levels(raw_book, "asks")
    bids = arb_parse_levels(raw_book, "bids")
    asks.sort(key=lambda x: x[0])
    bids.sort(key=lambda x: x[0], reverse=True)
    if not asks or not bids:
        return None
    ask, bid = asks[0][0], bids[0][0]
    if bid >= ask:
        return None
    mid = (ask + bid) / 2
    spread = (ask - bid) / mid
    if spread > ARB_MAX_BOOK_SPREAD:
        return None
    return {"asks": asks, "bids": bids, "ask": ask, "bid": bid,
            "mid": mid, "spread": spread, "received_at": time.time()}


def arb_buy_from_asks(asks, budget):
    remaining, quantity, spent = budget, 0.0, 0.0
    for price, available in asks:
        take = min(available, remaining / price)
        if take <= 0:
            continue
        quantity += take
        cost = take * price
        spent += cost
        remaining -= cost
        if remaining <= 1e-10:
            break
    return quantity, spent


def arb_sell_into_bids(bids, quantity):
    remaining, received, sold = quantity, 0.0, 0.0
    for price, available in bids:
        take = min(available, remaining)
        if take <= 0:
            continue
        received += take * price
        sold += take
        remaining -= take
        if remaining <= 1e-10:
            break
    return sold, received


def run_arbitrage_scan():
    """Read-only screening. Signals are indicative, not executable guarantees."""
    global last_arb_report, last_arb_scan_time, arb_scan_running
    if not ARB_ENABLED:
        return
    with arb_lock:
        if arb_scan_running:
            return
        arb_scan_running = True

    started_at = time.time()
    books = {"Nobitex": {}, "Bitpin": {}, "OMPFinex": {}}
    errors = []
    try:
        # Nobitex public all-orderbooks endpoint.
        try:
            payload = arb_get_json("https://apiv2.nobitex.ir/v3/orderbook/all")
            for symbol, raw in payload.items():
                symbol = str(symbol).upper()
                if symbol.endswith("USDT"):
                    coin = symbol[:-4]
                    if coin in ARB_COINS:
                        book = arb_normalize_book(raw)
                        if book:
                            books["Nobitex"][coin] = book
        except Exception as exc:
            errors.append("Nobitex: " + type(exc).__name__)

        # Bitpin: only selected USDT markets, not all hundreds of markets.
        try:
            markets = arb_get_json("https://api.bitpin.org/api/v1/mkt/markets/")
            candidates = []
            for item in markets if isinstance(markets, list) else []:
                if not isinstance(item, dict):
                    continue
                coin = str(item.get("base", "")).upper()
                if (coin in ARB_COINS and str(item.get("quote", "")).upper() == "USDT"
                    and item.get("tradable") is True and item.get("suspended") is False):
                    candidates.append((coin, str(item.get("symbol", ""))))
            for coin, symbol in candidates:
                try:
                    raw = arb_get_json("https://api.bitpin.org/api/v1/mth/orderbook/" + symbol + "/")
                    book = arb_normalize_book(raw)
                    if book:
                        books["Bitpin"][coin] = book
                except Exception:
                    pass
                time.sleep(ARB_REQUEST_DELAY)
        except Exception as exc:
            errors.append("Bitpin: " + type(exc).__name__)

        # OMPFinex public endpoint. The v5 probe observed reversed side labels;
        # retain that empirically tested normalization, then validate spread/crossed book.
        try:
            payload = arb_get_json("https://api.ompfinex.com/v1/orderbook")
            data = payload.get("data", {}) if isinstance(payload, dict) else {}
            for symbol, raw in data.items():
                symbol = str(symbol).upper()
                if symbol.endswith("USDT"):
                    coin = symbol[:-4]
                    if coin in ARB_COINS and isinstance(raw, dict):
                        normalized_raw = {"asks": raw.get("bids", []), "bids": raw.get("asks", [])}
                        book = arb_normalize_book(normalized_raw)
                        if book:
                            books["OMPFinex"][coin] = book
        except Exception as exc:
            errors.append("OMPFinex: " + type(exc).__name__)

        # Ramzinex was HTTP 403 in repeated probe runs; do not bypass its restriction.
        try:
            arb_get_json("https://publicapi.ramzinex.com/exchange/api/v1.0/exchange/pairs")
            ramzinex_note = "پاسخ‌گو است، اما قالب دفتر سفارش هنوز اعتبارسنجی نشده؛ وارد محاسبه نیست."
        except requests.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else "نامشخص"
            ramzinex_note = f"HTTP {status}؛ از مقایسه خارج است."
        except Exception as exc:
            ramzinex_note = f"در دسترس نیست ({type(exc).__name__})."

        # Reject stale combined snapshots: all venues must have been sampled close together.
        all_times = [b["received_at"] for venue in books.values() for b in venue.values()]
        scan_span = (max(all_times) - min(all_times)) if len(all_times) > 1 else 0
        common = set.intersection(*(set(v) for v in books.values())) if books else set()
        trusted = {}
        for coin in common:
            vals = [books[name][coin]["mid"] for name in books]
            ref = median(vals)
            accepted = {name: books[name][coin] for name in books
                        if abs(books[name][coin]["mid"] / ref - 1) <= ARB_MAX_REFERENCE_DEVIATION}
            if len(accepted) == 3:
                trusted[coin] = accepted

        opportunities = []
        # Do not publish any candidate if snapshot acquisition itself took too long.
        snapshot_ok = scan_span <= ARB_MAX_CROSS_VENUE_AGE_SECONDS
        if snapshot_ok:
            for coin, venues in trusted.items():
                for buy_name, buy_book in venues.items():
                    qty, spent = arb_buy_from_asks(buy_book["asks"], ARB_BUDGET_USDT)
                    if qty <= 0 or spent < ARB_BUDGET_USDT * 0.999:
                        continue
                    for sell_name, sell_book in venues.items():
                        if sell_name == buy_name:
                            continue
                        sold, received = arb_sell_into_bids(sell_book["bids"], qty)
                        if sold + 1e-10 < qty:
                            continue
                        net = received * (1 - ARB_FEE_RATE) - spent * (1 + ARB_FEE_RATE)
                        pct = net / spent * 100
                        if pct >= ARB_MIN_NET_PROFIT_PERCENT:
                            opportunities.append((pct, coin, buy_name, sell_name, spent, received, net))
        opportunities.sort(reverse=True)

        lines = [
            "🔎 پایش آربیتراژ (فقط خواندن اطلاعات؛ بدون سفارش)",
            f"بازارهای سالم: نوبیتکس {len(books['Nobitex'])} | بیت‌پین {len(books['Bitpin'])} | OMPFinex {len(books['OMPFinex'])}",
            f"بازار مشترک سه‌گانه: {len(common)} | هم‌قیمت تأییدشده: {len(trusted)}",
            f"بازه زمانی دریافت داده‌ها: {scan_span:.1f} ثانیه",
            f"رمزینکس: {ramzinex_note}",
        ]
        if not snapshot_ok:
            lines.append("⚠️ داده‌های صرافی‌ها به‌اندازه کافی هم‌زمان دریافت نشدند؛ هیچ فرصتی گزارش نمی‌شود.")
        elif opportunities:
            lines.append(f"فرصت‌های غربال‌شده با سود خالص تخمینی ≥ {ARB_MIN_NET_PROFIT_PERCENT:.2f}%:")
            for pct, coin, buy_name, sell_name, spent, received, net in opportunities[:10]:
                lines.append(f"{coin}: خرید {buy_name} ← فروش {sell_name} | هزینه {spent:.4f} | دریافتی {received:.4f} | سود تخمینی {net:+.5f} USDT ({pct:.2f}%)")
        else:
            lines.append("در این بررسی فرصت قابل‌قبولی پیدا نشد.")
        lines.append("مهم: کارمزد ۰٫۲٪ فرضی هر سمت است؛ موجودی جداگانه، حداقل سفارش و امکان فروش هنوز تأیید نشده‌اند. این‌ها سیگنال قطعی معامله نیستند.")
        if errors:
            lines.append("خطاها: " + "؛ ".join(errors))
        report = "\n".join(lines)
        scanned = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
        with arb_lock:
            last_arb_report = report
            last_arb_scan_time = scanned
        print(report)
    except Exception as exc:
        print("Arbitrage scan error:", type(exc).__name__)
        with arb_lock:
            last_arb_report = "خطا در پایش آربیتراژ؛ لطفاً گزارش لاگ سرویس بررسی شود."
            last_arb_scan_time = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S UTC")
    finally:
        with arb_lock:
            arb_scan_running = False


def arbitrage_loop():
    print("Read-only arbitrage monitor started.")
    while True:
        started_at = time.time()
        run_arbitrage_scan()
        elapsed = time.time() - started_at
        time.sleep(max(60, ARB_SCAN_INTERVAL_SECONDS - elapsed))


# =====================================
# TRADING LOOP
# =====================================

def trading_loop():
    print("Smart trading bot started!")
    while True:
        cycle_start = time.time()

        with diagnostic_lock:
            diagnostic.clear()

        try:
            markets = get_markets()
            for symbol, info in markets:
                analyze(symbol, info)
                time.sleep(0.25)

            with diagnostic_lock:
                summary = dict(diagnostic)

            print("SCAN DIAGNOSTICS:", summary)

        except Exception as e:
            print("Trading loop error:", type(e).__name__)

        elapsed = time.time() - cycle_start
        print("Scan cycle finished in", round(elapsed, 1), "seconds.")
        time.sleep(max(5, SCAN_INTERVAL_SECONDS - elapsed))


# =====================================
# START BACKGROUND
# =====================================

def start_background():
    global started

    with start_lock:
        if started:
            return
        started = True

    threading.Thread(
        target=telegram_listener,
        daemon=True,
        name="telegram-listener"
    ).start()

    threading.Thread(
        target=trading_loop,
        daemon=True,
        name="trading-loop"
    ).start()

    if ARB_ENABLED:
        threading.Thread(
            target=arbitrage_loop,
            daemon=True,
            name="arbitrage-monitor"
        ).start()


start_background()
