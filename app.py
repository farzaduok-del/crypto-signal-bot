from flask import Flask, render_template_string
import requests
from datetime import datetime

app = Flask(__name__)
import main

API_URL = "https://apiv2.nobitex.ir/market/stats"

HTML = """
<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ربات معامله گر</title>
<style>
body {background:#101827;color:white;font-family:Arial;padding:15px}
h2 {color:#00d9a5;text-align:center}
.card {background:#202d40;padding:15px;margin:12px 0;border-radius:12px}
.green {color:#00e676}
.red {color:#ff5252}
</style>
</head>
<body>
<h2>ربات هوشمند ارز دیجیتال</h2>
<p>وضعیت: متصل به بازار نوبیتکس</p>
<p>تعداد بازارها: {{ coins|length }}</p>
{% for coin in coins %}
<div class="card">
<b>{{ coin.name }}</b>
<p>قیمت: {{ coin.price }}</p>
<p>تغییر ۲۴ ساعته:
<span class="{{ 'green' if coin.change >= 0 else 'red' }}">
{{ coin.change }}%
</span></p>
</div>
{% endfor %}
<p>این نسخه فقط اطلاعات بازار را نمایش می‌دهد.</p>
</body>
</html>
"""

@app.route("/")
def home():
    try:
        response = requests.get(API_URL, timeout=15)
        response.raise_for_status()
        data = response.json()

        stats = data.get("stats", {})
        coins = []

        for name, info in stats.items():
            if name == "global" or not isinstance(info, dict):
                continue

            try:
                price = float(info.get("latest", 0))
                change = float(info.get("dayChange", 0))

                if price > 0:
                    coins.append({
                        "name": name.upper(),
                        "price": f"{price:,.2f}",
                        "change": change
                    })
            except (ValueError, TypeError):
                continue

        coins.sort(key=lambda x: abs(x["change"]), reverse=True)

        return render_template_string(HTML, coins=coins)

    except Exception as e:
        return f"خطا در دریافت اطلاعات بازار: {e}", 503
        import main

if __name__ == "__main__":
    app.run()
