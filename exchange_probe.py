import time
import requests
from datetime import datetime, timezone

BASE = 2.0
# Temporary conservative assumption only; replace with verified account fee tiers.
FEE_RATE = 0.002
MIN_NET_PCT = 0.5
TIMEOUT = 15

S = requests.Session()
S.headers.update({"User-Agent": "Mozilla/5.0 (compatible; PublicMarketDataProbe/1.0)"})

def get(url):
    r = S.get(url, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()

def levels(book, side):
    raw = book.get(side, []) if isinstance(book, dict) else []
    out = []
    for x in raw:
        try:
            if isinstance(x, dict):
                p, q = float(x["price"]), float(x["amount"])
            else:
                p, q = float(x[0]), float(x[1])
            if p > 0 and q > 0:
                out.append((p, q))
        except (ValueError, TypeError, KeyError, IndexError):
            pass
    return out

def best(book):
    asks, bids = levels(book, "asks"), levels(book, "bids")
    if not asks or not bids:
        return None
    return min(asks, key=lambda x: x[0])[0], max(bids, key=lambda x: x[0])[0]

def main():
    print("گزارش نسخه دوم بررسی بازارها و فرصت آربیتراژ")
    print("UTC:", datetime.now(timezone.utc).isoformat())
    print("حالت: فقط دریافت اطلاعات عمومی؛ بدون ثبت سفارش")
    print(f"سرمایه فرضی هر فرصت: {BASE:.2f} USDT")
    print(f"کارمزد فرضی هر سمت: {FEE_RATE*100:.3f}% (باید با کارمزد واقعی حساب تأیید شود)")
    print()

    books = {"Nobitex": {}, "Bitpin": {}, "OMPFinex": {}}
    markets = {"Nobitex": set(), "Bitpin": set(), "OMPFinex": set()}

    # Nobitex: all public order books; only exact USDT quote markets.
    try:
        data = get("https://apiv2.nobitex.ir/v3/orderbook/all")
        for symbol, book in data.items():
            if symbol == "status" or not symbol.endswith("USDT") or symbol == "USDTUSDT":
                continue
            bp = best(book)
            if bp:
                base = symbol[:-4].upper()
                markets["Nobitex"].add(base)
                books["Nobitex"][base] = bp
        print(f"Nobitex: {len(markets['Nobitex'])} بازار USDT با دفتر سفارش معتبر")
    except Exception as e:
        print("Nobitex ERROR:", str(e)[:250])

    # Bitpin: discover active USDT markets, then request each public order book.
    try:
        rows = get("https://api.bitpin.org/api/v1/mkt/markets/")
        candidates = []
        for row in rows if isinstance(rows, list) else []:
            if (str(row.get("quote", "")).upper() == "USDT"
                and row.get("tradable") is True
                and row.get("suspended") is False):
                base = str(row.get("base", "")).upper()
                symbol = str(row.get("symbol", ""))
                if base and symbol:
                    candidates.append((base, symbol))
        print(f"Bitpin: {len(candidates)} بازار USDT فعال در فهرست بازارها")
        for base, symbol in candidates:
            try:
                book = get("https://api.bitpin.org/api/v1/mth/orderbook/" + symbol + "/")
                bp = best(book)
                if bp:
                    markets["Bitpin"].add(base)
                    books["Bitpin"][base] = bp
            except Exception:
                pass
            time.sleep(0.12)
        print(f"Bitpin: {len(markets['Bitpin'])} دفتر سفارش معتبر دریافت شد")
    except Exception as e:
        print("Bitpin ERROR:", str(e)[:250])

    # OMPFinex: all order books; key must end in USDT (not USDTIRR).
    try:
        data = get("https://api.ompfinex.com/v1/orderbook")
        rows = data.get("data", {}) if isinstance(data, dict) else {}
        for symbol, book in rows.items():
            if not symbol.upper().endswith("USDT") or symbol.upper() == "USDTUSDT":
                continue
            bp = best(book)
            if bp:
                base = symbol[:-4].upper()
                markets["OMPFinex"].add(base)
                books["OMPFinex"][base] = bp
        print(f"OMPFinex: {len(markets['OMPFinex'])} بازار USDT با دفتر سفارش معتبر")
    except Exception as e:
        print("OMPFinex ERROR:", str(e)[:250])

    # Ramzinex: test its public market-pairs endpoint; 403 is reported, never bypassed.
    print()
    try:
        get("https://publicapi.ramzinex.com/exchange/api/v1.0/exchange/pairs")
        print("Ramzinex: endpoint accessible; schema needs separate validation.")
    except requests.HTTPError as e:
        status = e.response.status_code if e.response is not None else "unknown"
        print(f"Ramzinex: HTTP {status}; market data unavailable from this runner.")
    except Exception as e:
        print("Ramzinex ERROR:", str(e)[:250])

    print()
    names = list(markets)
    common = set.intersection(*(markets[n] for n in names)) if names else set()
    print("تعداد بازارهای مشترک میان صرافی‌های قابل دسترس:", len(common))
    print("صرافی‌های مقایسه‌شده: Nobitex / Bitpin / OMPFinex")
    print("نمونه ارزهای مشترک:", ", ".join(sorted(common)[:60]) if common else "هیچ موردی تأیید نشد")

    opportunities = []
    for coin in common:
        for buy_ex in names:
            ask = books[buy_ex][coin][0]
            for sell_ex in names:
                if buy_ex == sell_ex:
                    continue
                bid = books[sell_ex][coin][1]
                if ask <= 0:
                    continue
                qty = BASE / ask
                gross = qty * bid - BASE
                buy_fee = BASE * FEE_RATE
                sell_fee = qty * bid * FEE_RATE
                net = gross - buy_fee - sell_fee
                net_pct = (net / BASE) * 100
                opportunities.append((net_pct, coin, buy_ex, sell_ex, ask, bid, net))

    opportunities.sort(reverse=True)
    print()
    print("بهترین فرصت‌های محاسبه‌شده (قیمت بهترین سطح دفتر سفارش؛ پیش از بررسی عمق کامل):")
    shown = 0
    for pct, coin, bx, sx, ask, bid, net in opportunities:
        if shown >= 20:
            break
        print(f"{coin}: خرید {bx} @ {ask:g} | فروش {sx} @ {bid:g} | سود خالص تخمینی {net:+.5f} USDT ({pct:+.3f}%)")
        shown += 1
    if not shown:
        print("فرصت قابل محاسبه‌ای پیدا نشد.")

    passed = [x for x in opportunities if x[0] >= MIN_NET_PCT]
    print()
    print(f"فرصت‌های بالاتر از آستانه فرضی {MIN_NET_PCT:.2f}%: {len(passed)}")
    print("هشدار مهم: این فقط غربال اولیه بر اساس بهترین قیمت یک سطح است؛ عمق سفارش، حداقل سفارش، کارمزد واقعی، موجودی جداگانه در هر صرافی و امکان برداشت/واریز هنوز تأیید نشده‌اند.")
    print("رمزینکس در محاسبات وارد نشده، چون API آن از محیط GitHub Actions پاسخ 403 داده است.")

if __name__ == "__main__":
    main()

