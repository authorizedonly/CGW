import os
import json
import requests
from datetime import datetime, timezone, timedelta
import math
import tempfile
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import sources

API_TOKEN = os.getenv("CRYPTOGAMMA_API_TOKEN", "")
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "")

ASSETS = ["BTC", "ETH"]
API_URL = "https://cryptogamma.io/api/public/snapshot"

MESSAGE_FILE = "last_messages.json"


def get_gamma_data(asset):
    failures = []
    providers = []
    if API_TOKEN:
        providers.append(("CryptoGamma", lambda: get_cryptogamma(asset)))
    providers.extend((("Deribit", lambda: sources.deribit(asset)),
                      ("Bybit", lambda: sources.bybit(asset))))
    for name, fetch in providers:
        try:
            data = fetch()
            print(f"{asset}: using {name}")
            return data
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            failures.append(f"{name}: {type(exc).__name__}: {exc}")
            print(f"{asset}: {failures[-1]}")
    raise RuntimeError(f"{asset}: all sources failed: " + "; ".join(failures))


def get_cryptogamma(asset):
    response = requests.get(API_URL, headers={"Authorization": f"Bearer {API_TOKEN}",
                                               "Accept": "application/json"},
                            params={"asset": asset}, timeout=30)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or not isinstance(data.get("metrics"), dict) or _to_float(data["metrics"].get("netGamma")) is None:
        raise ValueError("CryptoGamma returned no usable net gamma")
    data['source'] = 'CryptoGamma'
    return data


def create_chart(asset, data, filename):
    fig, ax = plt.subplots(figsize=(12, 6), layout="constrained")
    profile = data.get("profile")
    if profile:
        # Limit the display to the strongest strikes, while totals include the full chain.
        top = sorted(profile, key=lambda x: abs(x['call']) + abs(x['put']), reverse=True)[:20]
        top.sort(key=lambda x: x['strike'])
        positions = range(len(top))
        ax.bar(positions, [r['call'] / 1e6 for r in top], label='Calls (+)', color='#21a67a')
        ax.bar(positions, [r['put'] / 1e6 for r in top], label='Puts (−)', color='#e36565')
        ax.set_xticks(list(positions), [f"{r['strike']:,.0f}" for r in top], rotation=55, ha='right')
        ax.set_xlabel('Strike (USD) — 20 terbesar berdasarkan gross GEX')
        ax.set_ylabel('Estimated GEX per 1% move (USD millions)')
        ax.legend()
    else:
        metrics = data.get('metrics', {})
        values = [_to_float(metrics.get(k)) for k in ('callGamma', 'putGamma', 'netGamma')]
        labels = ['Call GEX', 'Put GEX', 'Net GEX']
        present = [(label, value) for label, value in zip(labels, values) if value is not None]
        ax.bar([x[0] for x in present], [x[1] / 1e6 for x in present], color=['#21a67a', '#e36565', '#578fe8'][:len(present)])
        ax.set_ylabel('Reported GEX (USD millions)')
    ax.axhline(0, color='black', linewidth=.7)
    ax.set_title(f"{asset} Gamma Exposure • {data.get('source', 'CryptoGamma')}")
    fig.text(.01, .01, 'Estimasi OI: call + / put −; bukan posisi dealer aktual.' if data.get('estimated') else 'Grafik lokal berdasarkan metrik API; bukan screenshot dashboard.', fontsize=8)
    fig.savefig(filename, dpi=120)
    plt.close(fig)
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
        number = float(text) * multiplier
        return number if math.isfinite(number) else None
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
        f"{data_timestamp} • {data.get('source', 'CryptoGamma')}\n"
        + ("Estimasi GEX/OI per 1% pergerakan harga; call positif, put negatif. Posisi dealer aktual tidak diketahui.\n" if data.get("estimated") else f"https://cryptogamma.io/dashboard/?asset={asset}")
    )

def load_old_messages():
    try:
        with open(MESSAGE_FILE) as f:
            data = json.load(f)
        # Legacy list has no asset mapping; keep until both assets are replaced.
        if isinstance(data, list):
            return {'legacy': [str(x) for x in data]}
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_message_ids(message_ids):
    temp = MESSAGE_FILE + '.tmp'
    with open(temp, 'w') as f:
        json.dump(message_ids, f)
    os.replace(temp, MESSAGE_FILE)


def delete_message(message_id):
    parts = urlsplit(DISCORD_WEBHOOK_URL)
    url = urlunsplit((parts.scheme, parts.netloc, parts.path.rstrip('/') + '/messages/' + str(message_id), parts.query, ''))
    try:
        response = requests.delete(url, timeout=30)
        if response.status_code in (200, 204, 404):
            return True
        print(f"Failed to delete old message: HTTP {response.status_code}")
    except requests.RequestException as exc:
        print(f"Failed to delete old message: {type(exc).__name__}")
    return False


def send_discord(asset, message, image_path):
    parts = urlsplit(DISCORD_WEBHOOK_URL)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query['wait'] = 'true'
    webhook_url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ''))
    with open(image_path, 'rb') as image_file:
        response = requests.post(webhook_url, data={'payload_json': json.dumps({'content': message})},
                                 files={'file': (os.path.basename(image_path), image_file, 'image/png')}, timeout=60)
    response.raise_for_status()
    message_id = response.json()['id']
    print(f"{asset} message sent: {message_id}")
    return message_id


def main():
    if not DISCORD_WEBHOOK_URL:
        raise RuntimeError('DISCORD_WEBHOOK_URL is required')
    state = load_old_messages()
    failed = False
    succeeded = []
    # IDs pending deletion survive failures and are retried on the next run.
    pending = state.get('pending', [])
    if not isinstance(pending, list):
        pending = []
    state['pending'] = [mid for mid in pending if not delete_message(mid)]
    save_message_ids(state)
    with tempfile.TemporaryDirectory() as directory:
        for asset in ASSETS:
            try:
                data = get_gamma_data(asset)
                chart = create_chart(asset, data, os.path.join(directory, f'{asset.lower()}_gamma.png'))
                message_id = send_discord(asset, build_message(asset, data), chart)
                old = state.get(asset)
                state[asset] = message_id
                if old:
                    state['pending'].append(old)
                # Persist the new ID before attempting deletion.
                save_message_ids(state)
                if old and delete_message(old):
                    state['pending'].remove(old)
                    save_message_ids(state)
                succeeded.append(asset)
            except Exception as exc:
                # Avoid logging webhook URL or credentials from request exceptions.
                print(f"{asset} failed: {type(exc).__name__}")
                failed = True
    if len(succeeded) == len(ASSETS):
        legacy = state.get('legacy', [])
        state['pending'].extend(legacy if isinstance(legacy, list) else [])
        state.pop('legacy', None)
        save_message_ids(state)
        state['pending'] = [mid for mid in state['pending'] if not delete_message(mid)]
        save_message_ids(state)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
