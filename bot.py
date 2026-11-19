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


def _to_float(value):
    """Convert numeric API values, including K/M/B suffixes, to float."""
    if value is None or isinstance(value, bool):
        return None

    text = str(value).strip().replace(",", "").replace("$", "").replace("%", "")
    if not text or text.upper() == "N/A":
        return None

    multiplier = 1
    suffix = text[-1:].upper()
    if suffix in ("K", "M", "B"):
        multiplier = {"K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[suffix]
        text = text[:-1]

    try:
        return float(text) * multiplier
    except ValueError:
        return None


def _display_text(value):
    """Show missing API fields as N/A instead of the literal None."""
    if value is None or value == "":
        return "N/A"
    return str(value)


def _format_price(value):
    number = _to_float(value)
    if number is None:
        return "N/A"
    if number.is_integer():
        return f"${number:,.0f}"
    return f"${number:,.2f}"


def _format_signed_currency(value):
    number = _to_float(value)
    if number is None:
        return "N/A"

    absolute = abs(number)
    if absolute >= 1_000_000_000:
        amount = f"{absolute / 1_000_000_000:.1f}B"
    elif absolute >= 1_000_000:
        amount = f"{absolute / 1_000_000:.1f}M"
    elif absolute >= 1_000:
        amount = f"{absolute / 1_000:.1f}K"
    else:
        amount = f"{absolute:,.0f}"

    sign = "-" if number < 0 else "+"
    return f"{sign}${amount}"


def _format_ratio(value):
    number = _to_float(value)
    if number is None:
        return _display_text(value)
    return f"{number:.2f}"


def _volatility_as_percent(value):
    number = _to_float(value)
    if number is None:
        return None

    # Jika API memberi nilai desimal (misalnya 0.72), ubah menjadi 72%.
    # Jika sudah dalam persen (misalnya 72.0 atau "72%"), jangan dikali lagi.
    has_percent_sign = isinstance(value, str) and "%" in value
    if not has_percent_sign and 0 < abs(number) <= 1:
        number *= 100
    return number


def _format_volatility(value):
    number = _volatility_as_percent(value)
    if number is None:
        return _display_text(value)
    return f"{number:.1f}%"


def _format_volatility_premium(implied_value, realized_value, api_premium=None):
    # Gunakan volPremium dari API bila tersedia; jika tidak, hitung dari IV - RV.
    if api_premium is not None:
        premium_number = _to_float(api_premium)
        if premium_number is not None:
            has_percent_sign = isinstance(api_premium, str) and "%" in api_premium
            if not has_percent_sign and 0 < abs(premium_number) <= 1:
                premium_number *= 100
            return f"{premium_number:+.1f}% IV Premium"

    implied = _volatility_as_percent(implied_value)
    realized = _volatility_as_percent(realized_value)
    if implied is None or realized is None:
        return "N/A"

    difference = implied - realized
    return f"{difference:+.1f}% IV Premium"


def _format_data_timestamp(data):
    """Prefer API generatedAt; fall back to local retrieval time honestly."""
    generated_at = data.get("generatedAt")
    if generated_at:
        try:
            timestamp = datetime.fromisoformat(
                str(generated_at).replace("Z", "+00:00")
            )
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=timezone.utc)
            wib = timezone(timedelta(hours=7))
            local_timestamp = timestamp.astimezone(wib)
            return f"Updated {local_timestamp.strftime('%d %b %Y, %H:%M WIB')}"
        except (TypeError, ValueError):
            pass

    wib = timezone(timedelta(hours=7))
    retrieved_at = datetime.now(timezone.utc).astimezone(wib)
    return f"Retrieved {retrieved_at.strftime('%d %b %Y, %H:%M WIB')}"


def build_message(asset, data):
    metrics = data.get("metrics", {}) or {}
    squeeze = data.get("squeezeLevels", {}) or {}
    volatility = data.get("volatilityData", {}) or {}
    flow = data.get("flowData", {}) or {}
    risk = data.get("riskMetrics", {}) or {}

    current_price = squeeze.get("currentPrice")
    net_gamma = metrics.get("netGamma")

    # Regime berasal dari bias API; label long/short gamma dihitung dari tanda Net GEX.
    bias = _display_text(metrics.get("bias"))
    net_gamma_number = _to_float(net_gamma)
    if net_gamma_number is None:
        gamma_regime = "Gamma Regime N/A"
    elif net_gamma_number > 0:
        gamma_regime = "Long Gamma"
    elif net_gamma_number < 0:
        gamma_regime = "Short Gamma"
    else:
        gamma_regime = "Neutral Gamma"

    regime = gamma_regime if bias == "N/A" else f"{bias.upper()} ({gamma_regime})"

    realized_vol = volatility.get("realizedVol")
    implied_vol = volatility.get("impliedVol")
    volatility_premium = _format_volatility_premium(
        implied_vol,
        realized_vol,
        volatility.get("volPremium"),
    )

    hedging_flow = risk.get("deltaHedging")
    if hedging_flow in (None, ""):
        call_flow = _display_text(flow.get("callFlow"))
        put_flow = _display_text(flow.get("putFlow"))
        if call_flow == "N/A" and put_flow == "N/A":
            hedging_flow = "N/A"
        else:
            hedging_flow = f"Calls: {call_flow} / Puts: {put_flow}"

    data_timestamp = _format_data_timestamp(data)

    return (
        f"{asset} OPTIONS GAMMA EXPOSURE (GEX)\n"
        f"Price: {_format_price(current_price)}  |  Regime: {regime}\n\n"
        f"GAMMA PROFILE\n"
        f"• Net GEX: {_format_signed_currency(net_gamma)}  "
        f"(Calls: {_format_signed_currency(metrics.get('callGamma'))} / "
        f"Puts: {_format_signed_currency(metrics.get('putGamma'))})\n"
        f"• Put/Call Ratio: {_format_ratio(metrics.get('putCallRatio'))}\n\n"
        f"KEY STRIKE LEVELS\n"
        f"• Breakout: {_format_price(squeeze.get('breakout'))}\n"
        f"• Resistance: {_format_price(squeeze.get('resistance'))}\n"
        f"• Support: {_format_price(squeeze.get('support'))}\n\n"
        f"VOLATILITY & DEALER RISK\n"
        f"• IV vs RV: {_format_volatility(implied_vol)} vs "
        f"{_format_volatility(realized_vol)} ({volatility_premium})\n"
        f"• Hedging Flow: {_display_text(hedging_flow)}\n"
        f"• Squeeze Risk: {_display_text(risk.get('squeezeRisk'))}  |  "
        f"Pin Risk: {_display_text(risk.get('pinRisk'))}\n\n"
        f"{data_timestamp} • cryptogamma.io\n"
        f"https://cryptogamma.io/dashboard/?asset={asset}"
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
