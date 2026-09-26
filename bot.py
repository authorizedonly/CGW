import os
import json
import requests
from datetime import datetime, timezone, timedelta
from playwright.sync_api import sync_playwright

API_TOKEN = os.environ["CRYPTOGAMMA_API_TOKEN"]
DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]

ASSETS = ["BTC", "ETH"]
API_URL = "https://cryptogamma.io/api/public/snapshot"

MESSAGE_FILE = "last_messages.json"


def get_gamma_data(asset):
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
    return response.json()


def take_dashboard_screenshot(asset):
    url = f"https://cryptogamma.io/dashboard/?asset={asset}"
    filename = f"cryptogamma_{asset.lower()}.png"

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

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

        # Tunggu chart dinamis selesai render
        page.wait_for_timeout(5000)

        page.screenshot(
            path=filename,
            full_page=True
        )

        browser.close()

    return filename


def build_message(asset, data):
    metrics = data.get("metrics", {})
    squeeze = data.get("squeezeLevels", {})
    volatility = data.get("volatilityData", {})
    flow = data.get("flowData", {})
    risk = data.get("riskMetrics", {})

    current_price = squeeze.get("currentPrice", 0)

    wib = timezone(timedelta(hours=7))
    now = datetime.now(timezone.utc).astimezone(wib)

    return (
        f"📊 **{asset} GAMMA EXPOSURE**\n\n"
        f"💰 Price: `${current_price:,.2f}`\n"
        f"⚡ Net Gamma: `{metrics.get('netGamma')}`\n"
        f"📈 Call Gamma: `{metrics.get('callGamma')}`\n"
        f"📉 Put Gamma: `{metrics.get('putGamma')}`\n\n"
        f"🎯 **Squeeze Levels**\n"
        f"🟢 Support: `${squeeze.get('support')}`\n"
        f"🔴 Resistance: `${squeeze.get('resistance')}`\n"
        f"⚡ Breakout: `${squeeze.get('breakout')}`\n\n"
        f"📊 Bias: `{metrics.get('bias')}`\n"
        f"Put/Call Ratio: `{metrics.get('putCallRatio')}`\n\n"
        f"🌊 Call Flow: `{flow.get('callFlow')}`\n"
        f"🌊 Put Flow: `{flow.get('putFlow')}`\n\n"
        f"📉 Realized Vol: `{volatility.get('realizedVol')}`\n"
        f"📈 Implied Vol: `{volatility.get('impliedVol')}`\n\n"
        f"⚠️ Delta Hedging: `{risk.get('deltaHedging')}`\n"
        f"⚠️ Squeeze Risk: `{risk.get('squeezeRisk')}`\n"
        f"⚠️ Pin Risk: `{risk.get('pinRisk')}`\n\n"
        f"🕐 Updated: `{now.strftime('%d-%m-%Y %H:%M WIB')}`\n"
        f"🔗 https://cryptogamma.io/dashboard/?asset={asset}"
    )


def load_old_messages():
    if not os.path.exists(MESSAGE_FILE):
        return []

    try:
        with open(MESSAGE_FILE, "r") as f:
            return json.load(f)
    except Exception:
        return []


def save_message_ids(message_ids):
    with open(MESSAGE_FILE, "w") as f:
        json.dump(message_ids, f)


def delete_old_messages():
    old_messages = load_old_messages()

    if not old_messages:
        print("Tidak ada pesan lama untuk dihapus.")
        return

    print(f"Menghapus {len(old_messages)} pesan lama...")

    for message_id in old_messages:

        delete_url = (
            f"{DISCORD_WEBHOOK_URL}/messages/{message_id}"
        )

        response = requests.delete(
            delete_url,
            timeout=30
        )

        if response.status_code in (200, 204):
            print(f"✅ Deleted: {message_id}")

        elif response.status_code == 404:
            print(f"Pesan {message_id} sudah tidak ada.")

        else:
            print(
                f"⚠️ Gagal menghapus {message_id}: "
                f"{response.status_code}"
            )

    # Setelah dihapus, kosongkan daftar
    save_message_ids([])


def send_discord(asset, message, image_path):
    # ?wait=true membuat Discord mengembalikan data pesan
    # sehingga kita mendapatkan Message ID.
    webhook_url = DISCORD_WEBHOOK_URL + "?wait=true"

    payload = {
        "content": message
    }

    with open(image_path, "rb") as image_file:

        response = requests.post(
            webhook_url,
            data={
                "payload_json": json.dumps(payload)
            },
            files={
                "file": (
                    os.path.basename(image_path),
                    image_file,
                    "image/png"
                )
            },
            timeout=60
        )

    response.raise_for_status()

    result = response.json()

    message_id = result["id"]

    print(f"✅ {asset} message sent: {message_id}")

    return message_id


def main():

    # ==================================================
    # 1. HAPUS 2 PESAN GAMMA SEBELUMNYA
    # ==================================================

    delete_old_messages()

    new_message_ids = []

    # ==================================================
    # 2. BUAT + KIRIM BTC DAN ETH
    # ==================================================

    for asset in ASSETS:

        print(f"\nProcessing {asset}...")

        # Ambil data CryptoGamma
        data = get_gamma_data(asset)

        # Screenshot dashboard
        screenshot = take_dashboard_screenshot(asset)

        # Buat teks
        message = build_message(asset, data)

        # Kirim ke Discord
        message_id = send_discord(
            asset,
            message,
            screenshot
        )

        new_message_ids.append(message_id)

    # ==================================================
    # 3. SIMPAN ID 2 PESAN BARU
    # ==================================================

    save_message_ids(new_message_ids)

    print("\n================================")
    print("✅ BTC + ETH berhasil dikirim.")
    print("✅ Message IDs berhasil disimpan.")
    print("================================")


if __name__ == "__main__":
    main()
