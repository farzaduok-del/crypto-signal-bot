import time
import requests

from datetime import datetime, timezone
from statistics import median


# =====================================
# VERSION 6 - ARBITRAGE ANALYZER
# =====================================

TRADE_USDT = 2.0
FEE_RATE = 0.002

MAX_BOOK_SPREAD = 0.05
MAX_REFERENCE_DEVIATION = 0.05

MIN_NET_PROFIT_PERCENT = 0.5

TIMEOUT = 15
REQUEST_DELAY = 0.12

EXCLUDED_COINS = {"BTC"}

MIN_DEPTH_FILL_RATIO = 0.999
MAX_SLIPPAGE_PERCENT = 2.0

PAPER_MODE = True


# =====================================
# SESSION
# =====================================

SESSION = requests.Session()

SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (compatible; PublicMarketProbe/6.0)"
})


# =====================================
# HTTP
# =====================================

def get_json(url):

    response = SESSION.get(
        url,
        timeout=TIMEOUT
    )

    response.raise_for_status()

    return response.json()


# =====================================
# PARSE ORDERBOOK
# =====================================

def parse_levels(book, side):

    raw = book.get(side, []) if isinstance(book, dict) else []

    levels = []

    for item in raw:

        try:

            if isinstance(item, dict):

                price = float(item.get("price"))

                amount = float(
                    item.get(
                        "amount",
                        item.get(
                            "quantity",
                            item.get("volume")
                        )
                    )
                )

            else:

                price = float(item[0])
                amount = float(item[1])

            if price > 0 and amount > 0:

                levels.append((price, amount))

        except (
            ValueError,
            TypeError,
            KeyError,
            IndexError
        ):

            continue

    return levels


# =====================================
# NORMALIZE ORDERBOOK
# =====================================

def normalize_book(book):

    asks = parse_levels(book, "asks")
    bids = parse_levels(book, "bids")

    asks.sort(key=lambda x: x[0])

    bids.sort(
        key=lambda x: x[0],
        reverse=True
    )

    if not asks or not bids:

        return None, "سطح خرید یا فروش خالی"

    best_ask = asks[0][0]
    best_bid = bids[0][0]

    if best_bid >= best_ask:

        return None, "دفتر متقاطع/نامعتبر"

    mid = (best_ask + best_bid) / 2

    spread = (best_ask - best_bid) / mid

    if spread > MAX_BOOK_SPREAD:

        return None, f"اسپرد داخلی زیاد ({spread*100:.2f}%)"

    return {

        "asks": asks,
        "bids": bids,

        "ask": best_ask,
        "bid": best_bid,

        "mid": mid,
        "spread": spread

    }, None


# =====================================
# ADD BOOK
# =====================================

def add_book(books, rejected, exchange, coin, raw_book):

    normalized, reason = normalize_book(raw_book)

    if normalized:

        books[exchange][coin] = normalized

        return True

    rejected[exchange].append(
        (coin, reason)
    )

    return False


# =====================================
# BUY FROM ASKS
# =====================================

def buy_from_asks(asks, budget):

    remaining = budget

    qty = 0.0
    spent = 0.0

    for price, available in asks:

        take = min(
            available,
            remaining / price
        )

        if take <= 0:
            continue

        cost = take * price

        qty += take
        spent += cost

        remaining -= cost

        if remaining <= 1e-10:
            break

    fill_ratio = (
        spent / budget
        if budget > 0
        else 0
    )

    return qty, spent, fill_ratio


# =====================================
# SELL INTO BIDS
# =====================================

def sell_into_bids(bids, quantity):

    remaining = quantity

    received = 0.0
    sold = 0.0

    for price, available in bids:

        take = min(
            available,
            remaining
        )

        if take <= 0:
            continue

        received += take * price
        sold += take

        remaining -= take

        if remaining <= 1e-10:
            break

    return sold, received


# =====================================
# LOAD EXCHANGE BOOKS
# =====================================

def load_all_books():

    books = {
        "Nobitex": {},
        "Bitpin": {},
        "OMPFinex": {}
    }

    rejected = {
        name: []
        for name in books
    }

    # ---------------------------------
    # NOBITEX
    # ---------------------------------

    try:

        data = get_json(
            "https://apiv2.nobitex.ir/v3/orderbook/all"
        )

        for symbol, book in data.items():

            symbol = str(symbol).upper()

            if (
                symbol.endswith("USDT")
                and symbol != "USDTUSDT"
            ):

                add_book(
                    books,
                    rejected,
                    "Nobitex",
                    symbol[:-4],
                    book
                )

        print(
            f"Nobitex: دفتر سالم {len(books['Nobitex'])} "
            f"| ردشده {len(rejected['Nobitex'])}"
        )

    except Exception as exc:

        print(
            "Nobitex ERROR:",
            str(exc)[:180]
        )

    # ---------------------------------
    # BITPIN
    # ---------------------------------

    try:

        markets = get_json(
            "https://api.bitpin.org/api/v1/mkt/markets/"
        )

        candidates = [

            (
                str(item.get("base", "")).upper(),
                str(item.get("symbol", ""))
            )

            for item in markets

            if isinstance(item, dict)

            and str(item.get("quote", "")).upper() == "USDT"

            and item.get("tradable") is True

            and item.get("suspended") is False

        ]

        for coin, symbol in candidates:

            try:

                raw = get_json(
                    "https://api.bitpin.org/api/v1/mth/orderbook/"
                    + symbol + "/"
                )

                add_book(
                    books,
                    rejected,
                    "Bitpin",
                    coin,
                    raw
                )

            except Exception:

                rejected["Bitpin"].append(
                    (coin, "خطا در دریافت دفتر")
                )

            time.sleep(REQUEST_DELAY)

        print(
            f"Bitpin: بازار بررسی‌شده {len(candidates)} "
            f"| دفتر سالم {len(books['Bitpin'])} "
            f"| ردشده {len(rejected['Bitpin'])}"
        )

    except Exception as exc:

        print(
            "Bitpin ERROR:",
            str(exc)[:180]
        )

    # ---------------------------------
    # OMPFINEX
    # ---------------------------------

    try:

        data = get_json(
            "https://api.ompfinex.com/v1/orderbook"
        )

        payload = (
            data.get("data", {})
            if isinstance(data, dict)
            else {}
        )

        for symbol, book in payload.items():

            symbol = str(symbol).upper()

            if (
                symbol.endswith("USDT")
                and symbol != "USDTUSDT"
                and isinstance(book, dict)
            ):

                normalized_raw = {

                    "asks": book.get("bids", []),

                    "bids": book.get("asks", [])

                }

                add_book(
                    books,
                    rejected,
                    "OMPFinex",
                    symbol[:-4],
                    normalized_raw
                )

        print(
            f"OMPFinex: دفتر سالم {len(books['OMPFinex'])} "
            f"| ردشده {len(rejected['OMPFinex'])}"
        )

    except Exception as exc:

        print(
            "OMPFinex ERROR:",
            str(exc)[:180]
        )

    # ---------------------------------
    # RAMZINEX
    # ---------------------------------

    try:

        get_json(
            "https://publicapi.ramzinex.com/exchange/api/v1.0/exchange/pairs"
        )

        print(
            "Ramzinex: endpoint پاسخ داد؛ "
            "هنوز وارد محاسبه نمی‌شود."
        )

    except requests.HTTPError as exc:

        status = (
            exc.response.status_code
            if exc.response is not None
            else "نامشخص"
        )

        print(
            f"Ramzinex: HTTP {status}; کنار گذاشته شد."
        )

    except Exception as exc:

        print(
            "Ramzinex ERROR:",
            str(exc)[:150]
        )

    return books, rejected


# =====================================
# MAIN
# =====================================

def main():

    print(
        "گزارش نسخه ششم: تحلیل پیشرفته آربیتراژ"
    )

    print(
        "UTC:",
        datetime.now(timezone.utc).isoformat()
    )

    print(
        "فقط داده عمومی؛ هیچ سفارش واقعی ثبت نمی‌شود."
    )

    print(
        f"بودجه فرضی خرید: {TRADE_USDT:.2f} USDT "
        f"| کارمزد فرضی هر سمت: {FEE_RATE*100:.2f}%"
    )

    print()

    books, rejected = load_all_books()

    exchanges = list(books)

    common = set.intersection(
        *(set(books[name]) for name in exchanges)
    ) if exchanges else set()

    print()

    print(
        "بازارهای مشترک خام در هر سه صرافی:",
        len(common)
    )

    # ---------------------------------
    # REFERENCE FILTER
    # ---------------------------------

    trusted = {}

    rejected_symbols = []

    for coin in sorted(common):

        mids = [
            books[ex][coin]["mid"]
            for ex in exchanges
        ]

        reference = median(mids)

        accepted = {}
        bad = []

        for ex in exchanges:

            item = books[ex][coin]

            deviation = abs(
                item["mid"] / reference - 1
            )

            if deviation <= MAX_REFERENCE_DEVIATION:

                accepted[ex] = item

            else:

                bad.append(
                    (ex, deviation, item)
                )

        if len(accepted) >= 2:

            trusted[coin] = accepted

        if bad:

            rejected_symbols.append(
                (coin, reference, bad)
            )

    print(
        "نمادهای دارای دست‌کم دو دفتر هم‌قیمت و سالم:",
        len(trusted)
    )

    print(
        "نمادهای دارای صرافی حذف‌شده از قیمت مرجع:",
        len(rejected_symbols)
    )

    # ---------------------------------
    # REJECTED BOOKS
    # ---------------------------------

    print()

    print("نمونه دفترهای ردشده:")

    for ex in exchanges:

        examples = rejected[ex][:8]

        if examples:

            print(
                ex + ": " +
                " | ".join(
                    f"{coin} ({reason})"
                    for coin, reason in examples
                )
            )

        else:

            print(ex + ": موردی ثبت نشد.")

    # ---------------------------------
    # REFERENCE DEVIATIONS
    # ---------------------------------

    print()

    print("نمونه نمادهای دارای اختلاف قیمت مرجع:")

    for coin, reference, bad in rejected_symbols[:15]:

        details = " | ".join(

            f"{ex}: mid {item['mid']:g}, "
            f"deviation {dev*100:.1f}%"

            for ex, dev, item in bad

        )

        print(
            f"{coin}: مرجع {reference:g} | {details}"
        )

    # =================================
    # ARBITRAGE CALCULATION
    # =================================

    opportunities = []

    for coin, venues in trusted.items():

        if coin in EXCLUDED_COINS:
            continue

        names = list(venues)

        for buy_ex in names:

            buy_book = venues[buy_ex]

            buy_budget = (
                TRADE_USDT / (1 + FEE_RATE)
            )

            quantity, spent, fill_ratio = buy_from_asks(
                buy_book["asks"],
                buy_budget
            )

            if quantity <= 0 or spent <= 0:
                continue

            if fill_ratio < MIN_DEPTH_FILL_RATIO:
                continue

            buy_slippage = (
                (spent / quantity / buy_book["ask"]) - 1
            ) * 100

            if buy_slippage > MAX_SLIPPAGE_PERCENT:
                continue

            for sell_ex in names:

                if sell_ex == buy_ex:
                    continue

                sell_book = venues[sell_ex]

                sold, received = sell_into_bids(
                    sell_book["bids"],
                    quantity
                )

                if sold + 1e-10 < quantity:
                    continue

                average_buy = spent / quantity

                average_sell = received / sold

                sell_slippage = (
                    (sell_book["bid"] / average_sell) - 1
                ) * 100

                if sell_slippage > MAX_SLIPPAGE_PERCENT:
                    continue

                buy_fee = spent * FEE_RATE

                sell_fee = received * FEE_RATE

                total_cost = spent + buy_fee

                total_received = received - sell_fee

                net = total_received - total_cost

                net_pct = (
                    net / total_cost
                ) * 100

                opportunities.append(
                    (
                        net_pct,
                        coin,
                        buy_ex,
                        sell_ex,
                        spent,
                        quantity,
                        received,
                        average_buy,
                        average_sell,
                        net,
                        buy_slippage,
                        sell_slippage
                    )
                )

    # ---------------------------------
    # SORT AND FILTER
    # ---------------------------------

    opportunities.sort(
        key=lambda x: x[0],
        reverse=True
    )

    filtered = [
        x for x in opportunities
        if x[0] >= MIN_NET_PROFIT_PERCENT
    ]

    print()

    print(
        f"فرصت‌های عبورکرده از فیلتر سود خالص "
        f"{MIN_NET_PROFIT_PERCENT:.2f}%: {len(filtered)}"
    )

    if not filtered:

        print(
            "هیچ فرصتی با فیلترهای فعلی تأیید نشد."
        )

    # ---------------------------------
    # DISPLAY OPPORTUNITIES
    # ---------------------------------

    for (
        pct, coin, bx, sx, spent, qty,
        received, ask, bid, net,
        buy_slippage, sell_slippage
    ) in filtered[:15]:

        print(
            f"{coin}: خرید {bx} / فروش {sx} | "
            f"میانگین خرید {ask:.8g} | "
            f"میانگین فروش {bid:.8g} | "
            f"مقدار {qty:.8g} | "
            f"هزینه خرید {spent:.4f} USDT | "
            f"دریافتی فروش {received:.4f} USDT | "
            f"سود خالص تخمینی {net:+.5f} USDT "
            f"({pct:+.3f}%) | "
            f"لغزش خرید {buy_slippage:.3f}% | "
            f"لغزش فروش {sell_slippage:.3f}%"
        )

    # ---------------------------------
    # FINAL NOTES
    # ---------------------------------

    print()

    print("توضیح مهم:")

    print(
        "- محاسبه خرید و فروش با احتساب کارمزد فرضی و لغزش قیمت انجام می‌شود."
    )

    print(
        "- هزینه انتقال شبکه هنوز محاسبه نشده و نامشخص است."
    )

    print(
        "- کارمزد واقعی، حداقل سفارش و دقت مقدار باید جداگانه بررسی شوند."
    )

    print(
        "- فروش در صرافی مقصد فقط در صورت داشتن موجودی همان کوین ممکن است."
    )

    print(
        "- داده‌ها عمومی هستند و هیچ سفارش یا معامله واقعی ثبت نمی‌شود."
    )

    print(
        "- بیت‌کوین از فرصت‌های آربیتراژ حذف شده است."
    )


# =====================================
# START
# =====================================

if __name__ == "__main__":

    main()
