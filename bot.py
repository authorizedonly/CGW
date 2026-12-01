import os
import json
import requests
from datetime import datetime, timezone, timedelta
import math
import tempfile
from contextlib import ExitStack
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import plotly.graph_objects as go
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
    if not isinstance(data, dict) or not isinstance(data.get("metrics"), dict):
        raise ValueError("CryptoGamma returned invalid metrics")
    metrics = data["metrics"]
    levels = data.get("squeezeLevels")
    price = _to_float(levels.get("currentPrice")) if isinstance(levels, dict) else None
    net = _to_float(metrics.get("netGamma"))
    sides = [_to_float(metrics.get(key)) for key in ("callGamma", "putGamma")]
    # A zero net can be real when call and put gamma offset. An all-zero
    # snapshot with a zero/missing price is an incomplete upstream response.
    if price is None or price <= 0 or net is None:
        raise ValueError("CryptoGamma snapshot has no valid price or net gamma")
    if net == 0 and not any(value is not None and value != 0 for value in sides):
        raise ValueError("CryptoGamma snapshot has no nonzero gamma data")
    timestamp = data.get("generatedAt")
    if timestamp:
        try:
            generated = datetime.fromisoformat(str(timestamp).replace("Z", "+00:00"))
            if generated.tzinfo is None:
                generated = generated.replace(tzinfo=timezone.utc)
            age = datetime.now(timezone.utc) - generated.astimezone(timezone.utc)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError("CryptoGamma snapshot has invalid timestamp") from exc
        if age > timedelta(hours=24) or age < -timedelta(minutes=5):
            raise ValueError("CryptoGamma snapshot timestamp is stale or in the future")
    data['source'] = 'CryptoGamma'
    return data


def create_chart(asset, data, filename):
    """Readable overview for Discord; never infer levels not in the data."""
    metrics = data.get('metrics', {}) or {}
    price = (data.get('squeezeLevels', {}) or {}).get('currentPrice')
    net = _to_float(metrics.get('netGamma'))
    source = data.get('source', 'CryptoGamma')
    estimated = data.get('estimated', False)
    fig, ax = plt.subplots(figsize=(12, 8))
    fig.patch.set_facecolor('#101827')
    ax.set_facecolor('#182337')
    fig.subplots_adjust(left=.20, right=.94, top=.70, bottom=.23)
    fig.text(.07, .94, f'{asset}  |  RINGKASAN GAMMA', color='white', fontsize=21, weight='bold')
    fig.text(.07, .885, f'Sumber: {source}  •  {_format_data_timestamp(data)}', color='#b7c7d9', fontsize=10)
    fig.text(.07, .82, f"Harga: {_format_price(price)}     Net GEX: {_format_signed_currency(net)}",
             color='white', fontsize=16, weight='bold', parse_math=False)
    unit = 'Estimasi USD per 1% perubahan harga' if estimated else 'Nilai agregat dilaporkan sumber (USD)'
    fig.text(.07, .77, unit, color='#b7c7d9', fontsize=10)
    profile = data.get('profile') or []
    if profile:
        # Select by gross call+put exposure; show signed net, not support/resistance.
        top = sorted(profile, key=lambda x: abs(x['call']) + abs(x['put']), reverse=True)[:12]
        top.sort(key=lambda x: x['strike'])
        values = [(r['call'] + r['put']) / 1e6 for r in top]
        ax.barh(range(len(top)), values, color=['#30ce9a' if v >= 0 else '#ff7781' for v in values])
        ax.set_yticks(range(len(top)), [f"${r['strike']:,.0f}" for r in top])
        ax.set_ylabel('Strike (USD)', color='#d6e2ee')
        ax.set_title('Net GEX per strike  •  12 strike dengan gross GEX terbesar', color='white', loc='left', fontsize=11, pad=12)
    else:
        items = [(label, _to_float(metrics.get(key))) for label, key in
                 [('Call', 'callGamma'), ('Put', 'putGamma'), ('Net', 'netGamma')]]
        items = [(label, value) for label, value in items if value is not None]
        values = [value / 1e6 for _, value in items]
        ax.barh(range(len(items)), values, color=['#30ce9a' if value >= 0 else '#ff7781' for value in values])
        ax.set_yticks(range(len(items)), [label for label, _ in items])
        ax.set_title('GEX agregat dari CryptoGamma', color='white', loc='left', fontsize=11, pad=12)
    ax.axvline(0, color='#e0e6ee', linewidth=.8)
    ax.set_xlabel('Net GEX (juta USD' + (' per 1% pergerakan harga)' if estimated else ')'), color='#d6e2ee')
    ax.tick_params(colors='#d6e2ee', labelsize=9)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.grid(axis='x', color='#718096', alpha=.2)
    ax.set_axisbelow(True)
    fig.text(.07, .14, 'HIJAU = positif    •    MERAH = negatif    •    Semakin panjang, semakin besar nilainya',
             color='#edf4fa', fontsize=10, weight='bold')
    footer = ('Estimasi OI: call positif, put negatif. Arah posisi dealer sebenarnya tidak diketahui.\n'
              'Bukan prediksi harga, sinyal beli/jual, atau jaminan support/resistance.' if estimated else
              'Metrik agregat sesuai sumber; bukan prediksi harga atau sinyal beli/jual.')
    fig.text(.07, .07, footer, color='#bdcadd', fontsize=9, linespacing=1.5)
    try:
        fig.savefig(filename, dpi=120, facecolor=fig.get_facecolor())
    finally:
        plt.close(fig)
    return filename


def create_3d_chart(asset, data, filename):
    """Draw observed strike/expiry cells; no interpolation or future forecast."""
    cells = data.get('expiry_profile') or []
    if not cells:
        raise ValueError('No strike/expiry option data for 3D chart')
    expiries = sorted({row['expiry'] for row in cells})[:8]
    cells = [row for row in cells if row['expiry'] in expiries]
    # Rank strikes by gross exposure so balanced net GEX is not discarded.
    totals = {}
    for row in cells:
        totals[row['strike']] = totals.get(row['strike'], 0) + abs(row['call']) + abs(row['put'])
    strikes = sorted(sorted(totals, key=totals.get, reverse=True)[:15])
    cells = [row for row in cells if row['strike'] in strikes]
    fig = plt.figure(figsize=(13, 8), layout='constrained')
    ax = fig.add_subplot(111, projection='3d')
    for row in cells:
        value = (row['call'] + row['put']) / 1e6
        ax.bar3d(strikes.index(row['strike']), expiries.index(row['expiry']), min(0, value),
                 .65, .65, abs(value), color='#21a67a' if value >= 0 else '#e36565', shade=True)
    ax.set_xticks(range(len(strikes)), [f'{strike:,.0f}' for strike in strikes], rotation=45, ha='right', fontsize=8)
    ax.set_yticks(range(len(expiries)), expiries, fontsize=8)
    ax.set_xlabel('Strike (USD)', labelpad=14)
    ax.set_ylabel('Expiry (UTC)', labelpad=12)
    ax.set_zlabel('Net GEX / 1% (USD millions)', labelpad=10)
    ax.set_title(f"{asset} 3D GEX by strike and expiry • {data.get('source')}")
    ax.view_init(elev=27, azim=-58)
    fig.text(.02, .01, 'Current OI-based estimate; calls + / puts −. Not actual dealer positions or a forecast.\nNearest 8 expiries and 15 largest gross-GEX strikes; missing contracts are not interpolated.', fontsize=9)
    try:
        fig.savefig(filename, dpi=120)
    finally:
        plt.close(fig)
    return filename



def create_interactive_3d(asset, data, filename):
    """Standalone 3D option-chain visualization of measured expiry/strike cells."""
    cells = data.get('expiry_profile') or []
    if not cells:
        raise ValueError('No strike/expiry option data for interactive chart')
    expiries = sorted({row['expiry'] for row in cells})
    expiry_index = {expiry: index for index, expiry in enumerate(expiries)}
    fig = go.Figure()
    # Vertical lines and hoverable tips for each observed cell, without creating
    # synthetic points between strikes or expirations.
    for label, positive, color in (('GEX positif', True, '#22c992'), ('GEX negatif', False, '#f36c76')):
        selected = [row for row in cells if ((row['call'] + row['put']) >= 0) == positive]
        if not selected:
            continue
        xs, ys, zs = [], [], []
        for row in selected:
            x, y, z = row['strike'], expiry_index[row['expiry']], (row['call'] + row['put']) / 1e6
            xs.extend([x, x, None]); ys.extend([y, y, None]); zs.extend([0, z, None])
        fig.add_trace(go.Scatter3d(x=xs, y=ys, z=zs, mode='lines', line={'color': color, 'width': 5},
                                   hoverinfo='skip', showlegend=False))
        fig.add_trace(go.Scatter3d(
            x=[r['strike'] for r in selected], y=[expiry_index[r['expiry']] for r in selected],
            z=[(r['call'] + r['put']) / 1e6 for r in selected], mode='markers',
            marker={'size': 3, 'color': color}, name=label,
            customdata=[[r['expiry'], r['call'], r['put']] for r in selected],
            hovertemplate='Strike: $%{x:,.0f}<br>Expiry: %{customdata[0]} UTC<br>'
                          'Net GEX: $%{z:,.4f} juta / 1%<br>'
                          'Call: $%{customdata[1]:,.0f}<br>Put: $%{customdata[2]:,.0f}<extra></extra>'))
    fig.update_layout(
        title=f"{asset} • GEX 3D interaktif • {data.get('source', 'Unknown')}",
        template='plotly_dark', margin={'l': 0, 'r': 0, 't': 70, 'b': 90},
        scene={'xaxis_title': 'Strike (USD)', 'yaxis': {'title': 'Expiry (UTC, urutan)',
                'tickmode': 'array', 'tickvals': list(range(len(expiries))), 'ticktext': expiries},
               'zaxis_title': 'Net GEX / 1% (USD juta)'},
        annotations=[{'text': 'Estimasi OI saat ini: call + / put −; bukan posisi dealer aktual atau prediksi. '
                              'Sumbu expiry berjarak sama, bukan skala waktu.',
                      'xref': 'paper', 'yref': 'paper', 'x': .5, 'y': -.12,
                      'showarrow': False, 'font': {'size': 11}}])
    # Bundle plotly.js so the downloaded file works offline; no remote assets.
    fig.write_html(filename, include_plotlyjs=True, full_html=True,
                   config={'responsive': True, 'displaylogo': False})
    return filename

def get_3d_data(asset, data):
    if data.get('expiry_profile'):
        return data
    for fetch in (sources.deribit, sources.bybit):
        try:
            candidate = fetch(asset)
            if candidate.get('expiry_profile'):
                return candidate
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            print(f'{asset}: 3D source unavailable: {type(exc).__name__}')
    return None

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


def send_discord(asset, message, image_paths):
    if isinstance(image_paths, (str, os.PathLike)):
        image_paths = [image_paths]
    parts = urlsplit(DISCORD_WEBHOOK_URL)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query['wait'] = 'true'
    webhook_url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ''))
    with ExitStack() as stack:
        files = {f'files[{i}]': (os.path.basename(path), stack.enter_context(open(path, 'rb')), ('text/html' if str(path).lower().endswith('.html') else 'image/png'))
                 for i, path in enumerate(image_paths)}
        response = requests.post(webhook_url, data={'payload_json': json.dumps({'content': message})},
                                 files=files, timeout=60)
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
                charts = [chart]
                message = build_message(asset, data)
                try:
                    data_3d = get_3d_data(asset, data)
                    if data_3d is None:
                        raise ValueError('no expiry data')
                    charts.append(create_3d_chart(asset, data_3d, os.path.join(directory, f'{asset.lower()}_gamma_3d.png')))
                    message += f"\n3D: {data_3d['source']} • estimasi GEX saat ini per strike dan expiry, bukan prediksi."
                    try:
                        interactive = create_interactive_3d(asset, data_3d, os.path.join(directory, f'{asset.lower()}_gamma_3d_interaktif.html'))
                        charts.append(interactive)
                        message += " Unduh file HTML dan buka di browser untuk memutar dan zoom."
                    except Exception as exc:
                        print(f"{asset}: interactive chart unavailable: {type(exc).__name__}")
                        message += " Model interaktif tidak tersedia pada pembaruan ini."
                except Exception as exc:
                    print(f"{asset}: 3D chart unavailable: {type(exc).__name__}")
                    message += "\nGrafik 3D tidak tersedia pada pembaruan ini."
                message_id = send_discord(asset, message, charts)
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
