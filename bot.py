import os
import requests
from datetime import datetime, timezone, timedelta

COINGLASS_API_KEY = os.environ["COINGLASS_API_KEY"]
DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]

COINGLASS_URL = "https://open-api-v4.coinglass.com/api/option/info"


def get_options_info(symbol="BTC"):
    headers = {
        "CG-API-KEY": COINGLASS_API_KEY
    }

    params = {
        "symbol": symbol
    }

    response = requests.get(
        COINGLASS_URL,
        headers=headers,
        params=params,
        timeout=30
    )

    response.raise_for_status()

    data = response.json()

    if data.get("code") != "0":
        raise RuntimeError(f"CoinGlass API error: {data}")

    return data["data"]


def send_discord(message):
    payload = {
        "content": message
    }

    response = requests.post(
        DISCORD_WEBHOOK_URL,
        json=payload,
        timeout=30
    )

    response.raise_for_status()


def main():
    options = get_options_info("BTC")

    all_exchange = next(
        (x for x in options if x.get("exchange_name") == "All"),
        None
    )

    if not all_exchange:
        raise RuntimeError("Data 'All' tidak ditemukan.")

    now_wib = datetime.now(
        timezone.utc
    ).astimezone(
        timezone(timedelta(hours=7))
    )

    message = f"""
📊 **BTC OPTIONS DATA**

🕐 Update:
{now_wib.strftime("%d-%m-%Y %H:%M:%S WIB")}

💰 Open Interest:
${all_exchange.get("open_interest_usd", 0):,.0f}

📈 OI 24H:
{all_exchange.get("open_interest_change_24h", 0):.2f}%

📊 Volume 24H:
${all_exchange.get("volume_usd_24h", 0):,.0f}

📉 Volume Change:
{all_exchange.get("volume_change_percent_24h", 0):.2f}%

_Source: CoinGlass API_
"""

    send_discord(message)

    print("Data berhasil dikirim ke Discord.")


if __name__ == "__main__":
    main()
