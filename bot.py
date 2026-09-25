import os
import requests
from datetime import datetime, timezone, timedelta

API_TOKEN = os.environ["CRYPTOGAMMA_API_TOKEN"]
DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]

API_URL = "https://cryptogamma.io/api/public/snapshot"


def get_gamma_data(asset="BTC"):
    headers = {
        "Authorization": f"Bearer {API_TOKEN}",
        "Accept": "application/json",
    }

    params = {
        "asset": asset
    }

    response = requests.get(
        API_URL,
        headers=headers,
        params=params,
        timeout=30
    )

    response.raise_for_status()

    data = response.json()

    return data


def send_discord(data):
    metrics = data.get("metrics", {})
    squeeze = data.get("squeezeLevels", {})
    volatility = data.get("volatilityData", {})
    flow = data.get("flowData", {})
    risk = data.get("riskMetrics", {})

    current_price = squeeze.get("currentPrice")
    net_gamma = metrics.get("netGamma")
    call_gamma = metrics.get("callGamma")
    put_gamma = metrics.get("putGamma")
    bias = metrics.get("bias")
    pcr = metrics.get("putCallRatio")

    support = squeeze.get("support")
    resistance = squeeze.get("resistance")
    breakout = squeeze.get("breakout")

    realized_vol = volatility.get("realizedVol")
    implied_vol = volatility.get("impliedVol")
    vol_premium = volatility.get("volPremium")

    call_flow = flow.get("callFlow")
    put_flow = flow.get("putFlow")
    cp_ratio = flow.get("cpRatio")

    delta_hedging = risk.get("deltaHedging")
    squeeze_risk = risk.get("squeezeRisk")
    pin_risk = risk.get("pinRisk")

    wib = timezone(timedelta(hours=7))
    updated = datetime.now(timezone.utc).astimezone(wib)

    embed = {
        "title": "📊 BTC GAMMA EXPOSURE",
        "description": (
            f"**Current BTC:** ${current_price:,.2f}\n"
            f"**Dealer Bias:** {str(bias).upper()}"
        ),
        "fields": [
            {
                "name": "⚡ Gamma Exposure",
                "value": (
                    f"Net: `{net_gamma:,.2f}`\n"
                    f"Call: `{call_gamma:,.2f}`\n"
                    f"Put: `{put_gamma:,.2f}`"
                ),
                "inline": False
            },
            {
                "name": "🎯 Gamma / Squeeze Levels",
                "value": (
                    f"🟢 Support: `${support:,.0f}`\n"
                    f"🔴 Resistance: `${resistance:,.0f}`\n"
                    f"⚡ Breakout: `${breakout:,.0f}`"
                ),
                "inline": False
            },
            {
                "name": "📈 Options Positioning",
                "value": (
                    f"Put/Call Ratio: `{pcr}`"
                ),
                "inline": True
            },
            {
                "name": "🌊 24H Flow",
                "value": (
                    f"Call: `{call_flow}`\n"
                    f"Put: `{put_flow}`\n"
                    f"C/P: `{cp_ratio}`"
                ),
                "inline": True
            },
            {
                "name": "📉 Volatility",
                "value": (
                    f"Realized: `{realized_vol}%`\n"
                    f"Implied: `{implied_vol}%`\n"
                    f"Premium: `{vol_premium}%`"
                ),
                "inline": True
            },
            {
                "name": "⚠️ Risk Metrics",
                "value": (
                    f"Delta Hedging: `{delta_hedging}`\n"
                    f"Squeeze Risk: `{squeeze_risk}`\n"
                    f"Pin Risk: `{pin_risk}`"
                ),
                "inline": False
            }
        ],
        "footer": {
            "text": (
                f"CryptoGamma • "
                f"Updated {updated.strftime('%d-%m-%Y %H:%M WIB')}"
            )
        }
    }

    payload = {
        "embeds": [embed]
    }

    response = requests.post(
        DISCORD_WEBHOOK_URL,
        json=payload,
        timeout=30
    )

    response.raise_for_status()


def main():
    data = get_gamma_data("BTC")
    send_discord(data)
    print("Gamma data berhasil dikirim ke Discord.")


if __name__ == "__main__":
    main()
