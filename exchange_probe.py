import requests
import json

TIMEOUT = 15

URLS = {
    "Nobitex": "https://apiv2.nobitex.ir/v3/orderbook/all",
    "Bitpin": "https://api.bitpin.org/api/v1/mkt/markets/",
    "Ramzinex": "https://publicapi.ramzinex.com/exchange/api/v1.0/exchange/pairs",
    "OMPFinex": "https://api.ompfinex.com/v1/orderbook",
}

session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0",
    "Accept": "application/json"
})

for name, url in URLS.items():
    print("\n" + "=" * 45)
    print(name)
    print("=" * 45)

    try:
        response = session.get(url, timeout=TIMEOUT)
        print("HTTP:", response.status_code)

        data = response.json()

        if name == "Nobitex":
            markets = [
                symbol for symbol in data
                if symbol.endswith("USDT")
            ]
            print("USDT markets:", markets[:50])

        elif name == "Bitpin":
            print(json.dumps(
                data, ensure_ascii=False
            )[:5000])

        elif name == "Ramzinex":
            print(json.dumps(
                data, ensure_ascii=False
            )[:5000])

        elif name == "OMPFinex":
            print(json.dumps(
                data, ensure_ascii=False
            )[:5000])

    except Exception as error:
        print("ERROR:", str(error))
