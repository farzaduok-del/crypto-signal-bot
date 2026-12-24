"""
آزمایش اتصال عمومی به API چهار صرافی
این فایل فقط اطلاعات عمومی بازار را می‌خواند و هیچ سفارشی ثبت نمی‌کند.
اجرا: python exchange_probe.py
"""

import json
import sys
import requests
from datetime import datetime, timezone

TIMEOUT = 20

ENDPOINTS = {
    "Nobitex": "https://apiv2.nobitex.ir/v3/orderbook/all",
    "Bitpin": "https://api.bitpin.org/api/v1/mkt/markets/",
    "Ramzinex": "https://publicapi.ramzinex.com/exchange/api/v1.0/exchange/pairs",
    "OMPFinex": "https://api.ompfinex.com/v1/orderbook",
}

session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 (compatible; ExchangeProbe/1.0)",
    "Accept": "application/json",
})


def shorten(value, limit=4500):
    try:
        rendered = json.dumps(value, ensure_ascii=False, indent=2)
    except (TypeError, ValueError):
        rendered = str(value)
    return rendered[:limit] + ("\n... [خروجی کوتاه شد]" if len(rendered) > limit else "")


def find_usdt_strings(value, found=None):
    """جست‌وجوی مقدماتی نمادهای دارای USDT در پاسخ JSON."""
    if found is None:
        found = set()

    if isinstance(value, dict):
        for key, item in value.items():
            if isinstance(key, str) and "USDT" in key.upper():
                found.add(key)
            find_usdt_strings(item, found)
    elif isinstance(value, list):
        for item in value:
            find_usdt_strings(item, found)
    elif isinstance(value, str) and "USDT" in value.upper():
        found.add(value)

    return found


def probe(exchange, url):
    print("\n" + "=" * 72)
    print(exchange)
    print(url)
    print("-" * 72)

    try:
        response = session.get(url, timeout=TIMEOUT)
        print("HTTP status:", response.status_code)
        print("Content-Type:", response.headers.get("Content-Type", "نامشخص"))
        response.raise_for_status()

        try:
            data = response.json()
        except ValueError:
            print("پاسخ JSON نیست:")
            print(response.text[:1500])
            return

        candidates = sorted(find_usdt_strings(data))
        if candidates:
            print("\nمواردی که در پاسخ شامل USDT هستند (فقط سرنخ اولیه):")
            for item in candidates[:100]:
                print("-", item)

        print("\nنمونه پاسخ API:")
        print(shorten(data))

    except requests.Timeout:
        print("خطا: زمان پاسخ‌گویی تمام شد.")
    except requests.HTTPError as exc:
        body = exc.response.text[:1200] if exc.response is not None else ""
        print("خطای HTTP:", exc)
        if body:
            print("پاسخ سرور:", body)
    except requests.RequestException as exc:
        print("خطای اتصال:", repr(exc))
    except Exception as exc:
        print("خطای پیش‌بینی‌نشده:", repr(exc))


def main():
    print("گزارش آزمایش API صرافی‌ها")
    print("زمان UTC:", datetime.now(timezone.utc).isoformat())
    print("حالت: فقط خواندن اطلاعات عمومی؛ بدون سفارش و بدون کلید خصوصی")

    for exchange, url in ENDPOINTS.items():
        probe(exchange, url)

    print("\n" + "=" * 72)
    print("پایان آزمایش")
    print("توجه: وجود عبارت USDT در پاسخ، به‌تنهایی اثبات‌کننده بازار قابل معامله مشترک نیست.")
    print("برای تأیید نهایی باید نماد، واحد قیمت، وضعیت بازار و دفتر سفارش هر صرافی بررسی شود.")


if __name__ == "__main__":
    main()
