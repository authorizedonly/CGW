import os
import requests
from datetime import datetime, timezone, timedelta
from playwright.sync_api import sync_playwright

API_TOKEN = os.environ["CRYPTOGAMMA_API_TOKEN"]
DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]

API_URL = "https://cryptogamma.io/api/public/snapshot"


def get_gamma_data(asset="BTC"):
    headers = {
        "Authorization": f"Bearer {API_TOKEN}",
        "Accept": "application/json",
    }

    response = requests.get(
        API_URL,
        headers=headers,
        params={"asset": asset},
        timeout=30
    )

    response.raise_for_status()

    data = response.json()

    return data


def take_dashboard_screenshot(asset="BTC"):
    url = f"https://cryptogamma.io/dashboard/?asset={asset}"

    filename = f"cryptogamma_{asset.lower()}.png"

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True
        )

        page = browser.new_page(
            viewport={
                "width": 1920,
                "height": 1080
            },
            device_scale_factor=1
        )

        page.goto(
            url,
            wait_until="networkidle",
            timeout=60000
        )

        # Beri waktu untuk chart/elemen dinamis selesai render
        page.wait_for_timeout(5000)

        page.screenshot(
            path=filename,
            full_page=True
        )

        browser.close()

    return filename


def build_message(data):
    metrics = data.get("metrics", {})
    squeeze = data.get("squeezeLevels", {})
    volatility = data.get("volatilityData", {})
    flow = data.get("flowData", {})
    risk = data.get("riskMetrics", {})

    current_price = squeeze.get("currentPrice", 0)
    net_gamma = metrics.get("netGamma", 0)
    call_gamma = metrics.get("callGamma", 0)
    put_gamma = metrics.get("putGamma", 0)

    support = squeeze.get("support", 0)
    resistance = squeeze.get("resistance", 0)
    breakout = squeeze.get("breakout", 0)

    wib = timezone(timedelta(hours=7))

    updated = datetime.now(
        timezone.utc
    ).astimezone(wib)

    return f"""
📊 **BTC GAMMA EXPOSURE**

💰 Current Price:
`${current_price:,.2f}`

⚡ **Gamma Exposure**
Net: `{net_gamma:,.2f}`
Call: `{call_gamma:,.2f}`
Put: `{put_gamma:,.2f}`

🎯 **Squeeze Levels**
🟢 Support: `${support:,.0f}`
🔴 Resistance: `${resistance:,.0f}`
⚡ Breakout: `${breakout:,.0f}`

📉 **Volatility**
Realized: `{volatility.get("realizedVol")}`
Implied: `{volatility.get("impliedVol")}`
Premium: `{volatility.get("volPremium")}`

🌊 **Flow**
Call: `{flow.get("callFlow")}`
Put: `{flow.get("putFlow")}`
C/P: `{flow.get("cpRatio")}`

⚠️ **Risk**
Delta Hedging: `{risk.get("deltaHedging")}`
Squeeze Risk: `{risk.get("squeezeRisk")}`
Pin Risk: `{risk.get("pinRisk")}`

🕐 Updated:
`{updated.strftime("%d-%m-%Y %H:%M WIB")}`

🔗 https://cryptogamma.io/dashboard/?asset=BTC
"""


def send_discord(message, image_path):
    payload = {
        "content": message
    }

    with open(image_path, "rb") as image_file:

        response = requests.post(
            DISCORD_WEBHOOK_URL,
            data={
                "payload_json": __import__("json").dumps(payload)
            },
            files={
                "file": (
                    "cryptogamma_btc.png",
                    image_file,
                    "image/png"
                )
            },
            timeout=60
        )

    response.raise_for_status()


def main():

    # 1. Ambil data API
    data = get_gamma_data("BTC")

    # 2. Screenshot dashboard
    screenshot = take_dashboard_screenshot("BTC")

    # 3. Buat pesan
    message = build_message(data)

    # 4. Kirim teks + gambar ke Discord
    send_discord(message, screenshot)

    print("✅ Gamma data + screenshot berhasil dikirim.")


if __name__ == "__main__":
    main()
