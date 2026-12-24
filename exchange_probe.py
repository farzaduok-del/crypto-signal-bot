import time
import requests
from datetime import datetime, timezone

TRADE_USDT = 2.0
FEE = 0.002          # فرضی؛ بعداً با کارمزد واقعی جایگزین شود
MAX_PRICE_DEVIATION = 0.10  # اختلاف بیش از 10% بین قیمت‌های مرجع = مشکوک
TIMEOUT = 15
S = requests.Session()
S.headers.update({"User-Agent": "Mozilla/5.0"})

def get(url):
    r = S.get(url, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()

def parse_levels(book, side):
    raw = book.get(side, []) if isinstance(book, dict) else []
    result = []
    for item in raw:
        try:
            if isinstance(item, dict):
                price, amount = float(item["price"]), float(item["amount"])
            else:
                price, amount = float(item[0]), float(item[1])
            if price > 0 and amount > 0:
                result.append((price, amount))
        except (ValueError, TypeError, KeyError, IndexError):
            continue
    return result

def get_top(book):
    asks = parse_levels(book, "asks")
    bids = parse_levels(book, "bids")
    if not asks or not bids:
        return None
    # ترتیب APIها یکسان فرض نمی‌شود؛ مرتب‌سازی صریح
    asks.sort(key=lambda x: x[0])
    bids.sort(key=lambda x: x[0], reverse=True)
    return {"ask": asks[0], "bid": bids[0]}

def main():
    print("گزارش نسخه سوم: اعتبارسنجی قیمت و عمق سفارش")
    print("UTC:", datetime.now(timezone.utc).isoformat())
    print("فقط داده عمومی؛ هیچ سفارشی ثبت نمی‌شود.")
    print(f"اندازه فرضی معامله: {TRADE_USDT:.2f} USDT | کارمزد فرضی هر سمت: {FEE*100:.2f}%")
    print("قیمت‌هایی با اختلاف بیش از 10% بین صرافی‌ها فرصت آربیتراژ محسوب نمی‌شوند.")
    print()

    books = {"Nobitex": {}, "Bitpin": {}, "OMPFinex": {}}

    try:
        data = get("https://apiv2.nobitex.ir/v3/orderbook/all")
        for symbol, book in data.items():
            if symbol != "status" and symbol.endswith("USDT") and symbol != "USDTUSDT":
                top = get_top(book)
                if top:
                    books["Nobitex"][symbol[:-4].upper()] = top
        print("Nobitex دفترهای معتبر:", len(books["Nobitex"]))
    except Exception as e:
        print("Nobitex ERROR:", str(e)[:200])

    try:
        markets = get("https://api.bitpin.org/api/v1/mkt/markets/")
        candidates = [
            (str(x.get("base", "")).upper(), str(x.get("symbol", "")))
            for x in markets if isinstance(x, dict)
            and str(x.get("quote", "")).upper() == "USDT"
            and x.get("tradable") is True and x.get("suspended") is False
        ]
        for base, symbol in candidates:
            try:
                book = get("https://api.bitpin.org/api/v1/mth/orderbook/" + symbol + "/")
                top = get_top(book)
                if top:
                    books["Bitpin"][base] = top
            except Exception:
                pass
            time.sleep(0.15)
        print("Bitpin دفترهای معتبر:", len(books["Bitpin"]))
    except Exception as e:
        print("Bitpin ERROR:", str(e)[:200])

    try:
        data = get("https://api.ompfinex.com/v1/orderbook")
        for symbol, book in data.get("data", {}).items():
            symbol = symbol.upper()
            if symbol.endswith("USDT") and symbol != "USDTUSDT":
                top = get_top(book)
                if top:
                    books["OMPFinex"][symbol[:-4]] = top
        print("OMPFinex دفترهای معتبر:", len(books["OMPFinex"]))
    except Exception as e:
        print("OMPFinex ERROR:", str(e)[:200])

    try:
        get("https://publicapi.ramzinex.com/exchange/api/v1.0/exchange/pairs")
        print("Ramzinex: endpoint پاسخ داد؛ قالب داده نیازمند بررسی است.")
    except requests.HTTPError as e:
        status = e.response.status_code if e.response is not None else "نامشخص"
        print(f"Ramzinex: HTTP {status}; فعلاً در مقایسه وارد نمی‌شود.")
    except Exception as e:
        print("Ramzinex ERROR:", str(e)[:150])

    common = set.intersection(*(set(x) for x in books.values()))
    print()
    print("بازارهای مشترک دارای دفتر سفارش در هر سه صرافی:", len(common))
    print("نمادهای نمونه:", ", ".join(sorted(common)[:50]))

    valid = []
    suspicious = []
    for coin in sorted(common):
        rows = []
        for ex, markets in books.items():
            ask, bid = markets[coin]["ask"][0], markets[coin]["bid"][0]
            mid = (ask + bid) / 2
            rows.append((ex, ask, markets[coin]["ask"][1], bid, markets[coin]["bid"][1], mid))
        mids = [x[5] for x in rows]
        deviation = max(mids) / min(mids) - 1 if min(mids) > 0 else 999
        if deviation > MAX_PRICE_DEVIATION:
            suspicious.append((coin, deviation, rows))
            continue
        valid.append((coin, rows))

    print()
    print("بازارهای مشکوک به اختلاف واحد/نماد/داده:", len(suspicious))
    for coin, dev, rows in suspicious[:20]:
        vals = " | ".join(f"{ex}: ask {ask:g}, bid {bid:g}" for ex, ask, aq, bid, bq, mid in rows)
        print(f"{coin}: اختلاف قیمت مرجع {dev*100:.1f}% | {vals}")

    opps = []
    for coin, rows in valid:
        for buy_ex, buy_ask, buy_qty, _, _, _ in rows:
            for sell_ex, _, _, sell_bid, sell_qty, _ in rows:
                if buy_ex == sell_ex:
                    continue
                # خرید با بودجه 2 USDT و محدودیت مقدار سطح اول خرید و فروش
                qty = min(TRADE_USDT / buy_ask, buy_qty, sell_qty)
                spend = qty * buy_ask
                receive = qty * sell_bid
                if spend <= 0:
                    continue
                net = receive * (1 - FEE) - spend * (1 + FEE)
                pct = net / spend * 100
                opps.append((pct, coin, buy_ex, sell_ex, spend, qty, buy_ask, sell_bid, net))

    opps.sort(reverse=True)
    print()
    print("فرصت‌های اولیه پس از فیلتر اختلاف قیمت (حداکثر 15 مورد):")
    if not opps:
        print("موردی برای نمایش وجود ندارد.")
    for pct, coin, bx, sx, spend, qty, ask, bid, net in opps[:15]:
        print(f"{coin}: خرید {bx} @ {ask:g} / فروش {sx} @ {bid:g} | مبلغ قابل اجرا {spend:.4f} USDT | سود خالص تخمینی {net:+.5f} USDT ({pct:+.3f}%)")

    print()
    print("توجه: این گزارش هنوز اجرای واقعی را شبیه‌سازی کامل نمی‌کند؛ فقط سطح اول دفتر سفارش را می‌سنجد.")
    print("پیش از هر نتیجه‌گیری باید کارمزد واقعی، حداقل سفارش، موجودی جداگانه در هر صرافی، زمان به‌روزرسانی دفتر و امکان انتقال دارایی بررسی شود.")
    print("هیچ سفارش واقعی ثبت نشده است.")

if __name__ == "__main__":
    main()
