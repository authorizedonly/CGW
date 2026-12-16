"""Discord bot orchestration, reports and charts for public gamma estimates.

Market acquisition is in sources/market_stream, bounded assembly is in
synchronized_snapshot, and scenario calculations are in gamma_profile.
"""

import hashlib
import json
import math
import os
import shutil
import tempfile
import time
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import matplotlib
import numpy as np
import plotly.graph_objects as go
import requests

# Select the headless backend before importing pyplot, including in Actions.
matplotlib.use("Agg")
import matplotlib.pyplot as plt

import gamma_profile
import sources
import synchronized_snapshot

API_TOKEN = os.getenv("CRYPTOGAMMA_API_TOKEN", "")
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "")

ASSETS = ["BTC", "ETH"]
API_URL = "https://cryptogamma.io/api/public/snapshot"

MESSAGE_FILE = "last_messages.json"


# --- Data acquisition and validation ---


def get_gamma_data(asset):
    failures = []
    # CryptoGamma's snapshot is aggregate-only, so it cannot produce a
    # strike chart. Use a complete, internally consistent exchange chain.
    providers = [("Deribit", lambda: sources.deribit(asset))]
    if os.getenv("ALLOW_UNVERIFIED_BYBIT") == "1":
        providers.append(("Bybit", lambda: sources.bybit(asset)))
    for name, fetch in providers:
        try:
            data = fetch()
            validate_strike_profile(data)
            if data.get("estimated"):
                try:
                    rv = sources.realized_volatility_7d(asset)
                    data.setdefault("volatilityData", {})["realizedVol"] = f"{rv:.6f}%"
                    data["volatilityData"]["realizedSource"] = "Deribit index 7d hourly"
                except (
                    requests.RequestException,
                    ValueError,
                    KeyError,
                    TypeError,
                    OverflowError,
                ) as exc:
                    print(f"{asset}: RV unavailable: {type(exc).__name__}")
            print(f"{asset}: using {name}")
            return data
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            failures.append(f"{name}: {type(exc).__name__}: {exc}")
            print(f"{asset}: {failures[-1]}")
    raise RuntimeError(f"{asset}: all sources failed: " + "; ".join(failures))


def validate_strike_profile(data):
    if (
        not isinstance(data, dict)
        or not isinstance(data.get("profile"), list)
        or not data["profile"]
    ):
        raise ValueError("option chain has no strike profile")
    price = _to_float((data.get("squeezeLevels") or {}).get("currentPrice"))
    if price is None or price <= 0:
        raise ValueError("option chain has no valid price")
    for row in data["profile"]:
        if not isinstance(row, dict):
            raise ValueError("invalid strike profile row")
        strike, call, put = (_to_float(row.get(k)) for k in ("strike", "call", "put"))
        if strike is None or strike <= 0 or call is None or put is None:
            raise ValueError("invalid strike profile values")
    if not any(_to_float(r["call"]) or _to_float(r["put"]) for r in data["profile"]):
        raise ValueError("option chain has zero gamma across all strikes")


def get_cryptogamma(asset):
    response = requests.get(
        API_URL,
        headers={"Authorization": f"Bearer {API_TOKEN}", "Accept": "application/json"},
        params={"asset": asset},
        timeout=30,
    )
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
    if not timestamp:
        raise ValueError("CryptoGamma snapshot timestamp missing")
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
    # A recent generatedAt alone does not prove that the underlying prices are
    # fresh. Fail closed if the independent reference is unavailable.
    reference = sources.reference_index_price(asset)
    deviation = abs(price / reference - 1)
    if deviation > 0.05:
        raise ValueError(f"CryptoGamma price differs from Deribit index by {deviation:.1%}")
    data["source"] = "CryptoGamma"
    return data


# --- Strike and 3D visualizations ---


def select_chart_strikes(data, limit=12):
    """Include both displayed watch levels, then rank remaining by gross GEX."""
    profile = data["profile"]
    lower, upper = gamma_concentrations(data)
    selected = [row for row in profile if row["strike"] in (lower, upper)]
    chosen = {row["strike"] for row in selected}
    ranked = sorted(profile, key=lambda row: (-(abs(row["call"]) + abs(row["put"])), row["strike"]))
    selected.extend(row for row in ranked if row["strike"] not in chosen)
    return sorted(selected[:limit], key=lambda row: row["strike"])


def create_chart(asset, data, filename):
    """Readable overview for Discord; never infer levels not in the data."""
    validate_strike_profile(data)
    metrics = data.get("metrics", {}) or {}
    price = (data.get("squeezeLevels", {}) or {}).get("currentPrice")
    net = _to_float(metrics.get("netGamma"))
    source = data.get("source", "CryptoGamma")
    estimated = data.get("estimated", False)
    fig, ax = plt.subplots(figsize=(12, 8))
    fig.patch.set_facecolor("#101827")
    ax.set_facecolor("#182337")
    fig.subplots_adjust(left=0.20, right=0.94, top=0.70, bottom=0.23)
    fig.text(0.07, 0.94, f"{asset}  |  GEX PER STRIKE", color="white", fontsize=21, weight="bold")
    fig.text(
        0.07,
        0.885,
        f"Sumber: {source}  •  {_format_data_timestamp(data)}",
        color="#b7c7d9",
        fontsize=10,
    )
    fig.text(
        0.07,
        0.82,
        f"{data.get('price_type', 'Underlying median')}: {_format_price(price)}     Net GEX: {_format_signed_currency(net)}",
        color="white",
        fontsize=16,
        weight="bold",
        parse_math=False,
    )
    unit = (
        "Estimasi USD per 1% perubahan harga"
        if estimated
        else "Nilai agregat dilaporkan sumber (USD)"
    )
    fig.text(0.07, 0.77, unit, color="#b7c7d9", fontsize=10)
    profile = data.get("profile") or []
    if profile:
        # Select by gross call+put exposure; show signed net, not support/resistance.
        top = select_chart_strikes(data)
        values = [(r["call"] + r["put"]) / 1e6 for r in top]
        ax.barh(range(len(top)), values, color=["#30ce9a" if v >= 0 else "#ff7781" for v in values])
        ax.set_yticks(range(len(top)), [f"${r['strike']:,.0f}" for r in top])
        ax.set_ylabel("Strike (USD)", color="#d6e2ee")
        ax.set_title(
            "Net GEX per strike  •  strike pantauan + konsentrasi terbesar",
            color="white",
            loc="left",
            fontsize=11,
            pad=12,
        )
    ax.axvline(0, color="#e0e6ee", linewidth=0.8)
    ax.set_xlabel(
        "Net GEX (juta USD" + (" per 1% pergerakan harga)" if estimated else ")"), color="#d6e2ee"
    )
    ax.tick_params(colors="#d6e2ee", labelsize=9)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.grid(axis="x", color="#718096", alpha=0.2)
    ax.set_axisbelow(True)
    scenario = data.get("gamma_scenario")
    if scenario and scenario.get("reliable") and scenario.get("primary"):
        gamma_label = "Zero gamma / flip (model): " + _format_price(scenario["primary"]["price"])
        if len(scenario["roots"]) > 1:
            gamma_label += f" • {len(scenario['roots'])} crossings"
    else:
        gamma_label = "Zero gamma / flip: unavailable or no reliable crossing"
    fig.text(0.07, 0.19, gamma_label, color="#f8cb80", fontsize=10, weight="bold")
    fig.text(
        0.07,
        0.14,
        "HIJAU = positif    •    MERAH = negatif    •    Semakin panjang, semakin besar nilainya",
        color="#edf4fa",
        fontsize=10,
        weight="bold",
    )
    footer = (
        "Estimasi OI: call positif, put negatif. Arah posisi dealer sebenarnya tidak diketahui.\n"
        + (
            "OI Deribit tertunda 8 jam"
            if source == "Deribit"
            else "Keterlambatan OI belum diverifikasi"
        )
        + "; waktu harga/IV dan cakupan belum diverifikasi."
        if estimated
        else "Metrik agregat sesuai sumber; bukan prediksi harga atau sinyal beli/jual."
    )
    fig.text(0.07, 0.07, footer, color="#bdcadd", fontsize=9, linespacing=1.5)
    try:
        fig.savefig(filename, dpi=120, facecolor=fig.get_facecolor())
    finally:
        plt.close(fig)
    return filename


SURFACE_COLORS = [
    [0, "#461075"],
    [0.18, "#123cd3"],
    [0.36, "#12a6e8"],
    [0.5, "#36dca1"],
    [0.68, "#a7ed27"],
    [0.84, "#ffe229"],
    [1, "#f04b18"],
]


def surface_grid(data):
    """Interpolate between strikes within expiry, never extrapolate.

    Expiries are equally spaced categories, not a forecast or elapsed time scale.
    """
    cells = data.get("expiry_profile") or []
    if not cells:
        raise ValueError("No strike/expiry option data for 3D chart")
    expiries = sorted({row["expiry"] for row in cells})
    all_strikes = sorted({row["strike"] for row in cells})
    # Limit rendering cost while retaining observed strikes across the range.
    indices = np.unique(np.linspace(0, len(all_strikes) - 1, min(120, len(all_strikes)), dtype=int))
    strikes = np.array([all_strikes[i] for i in indices], dtype=float)
    matrix = np.full((len(expiries), len(strikes)), np.nan)
    for index, expiry in enumerate(expiries):
        group = sorted(
            (r["strike"], (r["call"] + r["put"]) / 1e6) for r in cells if r["expiry"] == expiry
        )
        x, z = zip(*group)
        if len(x) == 1:
            matrix[index, strikes == x[0]] = z[0]
        else:
            matrix[index] = np.interp(strikes, x, z, left=np.nan, right=np.nan)
    return strikes, expiries, matrix


def create_3d_chart(asset, data, filename):
    strikes, expiries, matrix = surface_grid(data)
    fig = plt.figure(figsize=(13, 8), facecolor="#0d1726")
    ax = fig.add_subplot(111, projection="3d", facecolor="#0d1726")
    valid = np.isfinite(matrix)
    bound = max(float(np.nanmax(np.abs(matrix))), 1e-12)
    from matplotlib.colors import LinearSegmentedColormap, Normalize

    cmap = LinearSegmentedColormap.from_list("gamma", [c[1] for c in SURFACE_COLORS])
    x, y = np.meshgrid(strikes, np.arange(len(expiries)))
    if (
        len(strikes) >= 2
        and len(expiries) >= 2
        and np.any(valid[:-1, :-1] & valid[1:, :-1] & valid[:-1, 1:] & valid[1:, 1:])
    ):
        ax.plot_surface(
            x, y, matrix, cmap=cmap, norm=Normalize(-bound, bound), linewidth=0, antialiased=True
        )
    else:
        ax.scatter(
            x[valid],
            y[valid],
            matrix[valid],
            c=matrix[valid],
            cmap=cmap,
            norm=Normalize(-bound, bound),
            s=35,
        )
    ticks = np.unique(np.linspace(0, len(expiries) - 1, min(8, len(expiries)), dtype=int))
    ax.set_yticks(ticks, [expiries[i] for i in ticks], fontsize=8)
    ax.set_xlabel("Strike (USD)", color="white", labelpad=12)
    ax.set_ylabel("Expiry (UTC, urutan)", color="white", labelpad=15)
    ax.set_zlabel("Net GEX / 1% (USD juta)", color="white", labelpad=10)
    ax.set_title(
        f"{asset} • GAMMA SURFACE • {data.get('source')}\n{_format_data_timestamp(data)}",
        color="white",
    )
    ax.tick_params(colors="white", labelsize=8)
    for axis in (ax.xaxis, ax.yaxis, ax.zaxis):
        axis.pane.set_facecolor((0.05, 0.09, 0.15, 1))
    ax.view_init(elev=23, azim=-58)
    fig.text(
        0.03,
        0.025,
        "Estimasi OI, bukan posisi dealer. "
        + (
            "OI Deribit tertunda 8 jam"
            if data.get("source") == "Deribit"
            else "Keterlambatan OI belum diverifikasi"
        )
        + "; waktu harga/IV dan cakupan tidak terverifikasi.\nSurface interpolasi antar strike dan expiry; expiry berjarak sama berdasarkan urutan.",
        color="white",
        fontsize=9,
    )
    try:
        fig.savefig(filename, dpi=120, facecolor=fig.get_facecolor())
    finally:
        plt.close(fig)
    return filename


def create_interactive_3d(asset, data, filename):
    strikes, expiries, matrix = surface_grid(data)
    bound = max(float(np.nanmax(np.abs(matrix))), 1e-12)
    # A surface needs at least one complete 2x2 region. Sparse chains remain
    # visible as observed/interpolated points rather than a fabricated surface.
    valid = np.isfinite(matrix)
    has_surface = (
        len(strikes) >= 2
        and len(expiries) >= 2
        and np.any(valid[:-1, :-1] & valid[1:, :-1] & valid[:-1, 1:] & valid[1:, 1:])
    )
    if has_surface:
        trace = go.Surface(
            x=strikes.tolist(),
            y=list(range(len(expiries))),
            z=matrix.tolist(),
            colorscale=SURFACE_COLORS,
            cmin=-bound,
            cmax=bound,
            connectgaps=False,
            colorbar={"title": "USD juta / 1%"},
            customdata=[[expiry] * len(strikes) for expiry in expiries],
            hovertemplate="Strike: $%{x:,.0f}<br>Expiry: %{customdata} UTC<br>Net GEX: $%{z:,.3f} juta / 1%<extra></extra>",
        )
    else:
        cells = data["expiry_profile"]
        index = {expiry: i for i, expiry in enumerate(expiries)}
        trace = go.Scatter3d(
            x=[r["strike"] for r in cells],
            y=[index[r["expiry"]] for r in cells],
            z=[(r["call"] + r["put"]) / 1e6 for r in cells],
            mode="markers",
            marker={
                "size": 4,
                "color": [(r["call"] + r["put"]) / 1e6 for r in cells],
                "colorscale": SURFACE_COLORS,
                "cmin": -bound,
                "cmax": bound,
                "showscale": True,
            },
            customdata=[r["expiry"] for r in cells],
            hovertemplate="Strike: $%{x:,.0f}<br>Expiry: %{customdata}<br>Net GEX: $%{z:,.3f} juta / 1%<extra></extra>",
        )
    fig = go.Figure(trace)
    fig.update_layout(
        title=f"{asset} • GAMMA SURFACE • {data.get('source', 'Unknown')}<br><sup>{_format_data_timestamp(data)}</sup>",
        template="plotly_dark",
        margin={"l": 0, "r": 0, "t": 80, "b": 90},
        scene={
            "xaxis_title": "Strike (USD)",
            "yaxis": {
                "title": "Expiry (UTC, urutan)",
                "tickmode": "array",
                "tickvals": list(range(len(expiries))),
                "ticktext": expiries,
            },
            "zaxis_title": "Net GEX / 1% (USD juta)",
        },
        annotations=[
            {
                "text": "Estimasi OI; call + / put −. Bukan posisi dealer aktual atau prediksi.<br>"
                + (
                    "OI Deribit tertunda 8 jam"
                    if data.get("source") == "Deribit"
                    else "Keterlambatan OI belum diverifikasi"
                )
                + "; waktu harga/IV dan cakupan belum terverifikasi.<br>"
                + "Surface interpolasi antar strike dan expiry; tanpa ekstrapolasi. Expiry berjarak sama.",
                "xref": "paper",
                "yref": "paper",
                "x": 0.5,
                "y": -0.13,
                "showarrow": False,
                "font": {"size": 11},
            }
        ],
    )
    fig.write_html(
        filename,
        include_plotlyjs=True,
        full_html=True,
        config={"responsive": True, "displaylogo": False},
    )
    return filename


def get_3d_data(asset, data):
    # Never silently combine a different venue's 3D data with the 2D report.
    return data if data.get("expiry_profile") else None


# --- Report formatting and interpretation ---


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
    generated_at = data.get("generatedAt") or data.get("observedAt")
    if generated_at:
        try:
            timestamp = datetime.fromisoformat(str(generated_at).replace("Z", "+00:00"))
            if timestamp.tzinfo is None:
                timestamp = timestamp.replace(tzinfo=timezone.utc)
            wib = timezone(timedelta(hours=7))
            local_timestamp = timestamp.astimezone(wib)
            return f"{'Retrieved' if data.get('observedAt') else 'Updated'} {local_timestamp.strftime('%d %b %Y, %H:%M WIB')}"
        except (TypeError, ValueError):
            pass

    wib = timezone(timedelta(hours=7))
    retrieved_at = datetime.now(timezone.utc).astimezone(wib)
    return f"Retrieved {retrieved_at.strftime('%d %b %Y, %H:%M WIB')}"


def gamma_concentrations(data):
    """Strongest put gamma below and call gamma above spot, not S/R predictions."""
    price = _to_float((data.get("squeezeLevels") or {}).get("currentPrice"))
    if price is None or price <= 0:
        return None, None
    below, above = [], []
    for row in data.get("profile") or []:
        if not isinstance(row, dict):
            continue
        strike, call, put = (_to_float(row.get(k)) for k in ("strike", "call", "put"))
        if strike is None or strike <= 0:
            continue
        if strike < price and put is not None and put < 0:
            below.append((abs(put), strike))
        if strike > price and call is not None and call > 0:
            above.append((call, strike))
    # Tie goes to the strike nearest spot, for deterministic output.
    put_wall = max(below, key=lambda p: (p[0], p[1]))[1] if below else None
    call_wall = max(above, key=lambda p: (p[0], -p[1]))[1] if above else None
    return put_wall, call_wall


def build_message(asset, data):
    """Render a single, compact report; never infer missing market timestamps."""
    metrics = data.get("metrics") or {}
    squeeze = data.get("squeezeLevels") or {}
    volatility = data.get("volatilityData") or {}
    quality = data.get("quality") or {}
    coverage = data.get("coverage") or {}
    source = str(data.get("source") or "Unknown")
    estimated = bool(data.get("estimated"))
    net = _to_float(metrics.get("netGamma"))
    lower, upper = gamma_concentrations(data)
    status = str(quality.get("status") or "UNKNOWN").upper()
    if status not in ("HEALTHY", "DEGRADED", "STALE", "INVALID"):
        status = "UNKNOWN"

    raw_time = data.get("observedAt") or data.get("generatedAt")
    try:
        if not raw_time:
            raise ValueError("missing time")
        parsed_time = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00"))
        if parsed_time.tzinfo is None:
            raise ValueError("timestamp has no timezone")
        local_time = parsed_time.astimezone(timezone(timedelta(hours=7)))
        prefix = "Retrieved" if data.get("observedAt") else "Source time"
        timestamp = f"{prefix} {local_time.strftime('%d %b %Y, %H:%M WIB')}"
        if not data.get("observedAt"):
            timestamp += " (retrieval time unavailable)"
    except (ValueError, TypeError, OverflowError):
        timestamp = "Retrieval time unavailable"

    if net is None:
        interpretation = "Net GEX is unavailable; no model interpretation is possible."
    elif estimated:
        sign = "positive" if net > 0 else "negative" if net < 0 else "zero"
        interpretation = (
            f"Modelled net GEX is {sign} under the call-positive / put-negative convention. "
        )
        if net < 0:
            interpretation += (
                "If dealers are short gamma, hedging may amplify moves in either direction. "
            )
        elif net > 0:
            interpretation += (
                "If dealers are long gamma, hedging may dampen moves in either direction. "
            )
        interpretation += "Actual dealer positioning is unknown."
    else:
        interpretation = "Source-reported net GEX; actual dealer positioning is unknown."

    iv, rv = volatility.get("impliedVol"), volatility.get("realizedVol")
    iv_number, rv_number = _volatility_as_percent(iv), _volatility_as_percent(rv)
    iv_info = ""
    if iv_number is not None:
        expiry = _display_text(volatility.get("ivExpiry"))
        strike = _format_price(volatility.get("ivStrike"))
        iv_info = f" ({expiry} | {strike})"
    difference = (
        f"{iv_number - rv_number:+.1f} percentage points"
        if iv_number is not None and rv_number is not None
        else "N/A"
    )
    gross = _format_signed_currency(metrics.get("grossGamma"))
    if gross.startswith("+"):
        gross = gross[1:]
    price_label = data.get("price_type") or "Underlying median"
    if price_label == "Deribit index":
        price_label = "Index"
    oi_label = "Put/Call OI" if estimated else "Put/Call (source)"
    oi_notice = quality.get("oi_notice")
    notices = {
        "Deribit OI dilaporkan tertunda 8 jam": "Deribit OI has an 8-hour reporting delay.",
        "Keterlambatan OI Bybit tidak terverifikasi": "Bybit OI delay is unverified.",
    }
    oi_notice = notices.get(oi_notice, oi_notice or "OI observation time unavailable.")
    price_notice = (
        "Option underlying median may be a forward, not spot."
        if price_label == "Underlying median"
        else None
    )
    coverage_notice = quality.get("coverage")
    coverage_notices = {
        "Cakupan instrumen aktif belum diverifikasi": "Active instrument coverage unverified.",
        "Active inverse metadata joined; exchange field timestamps unavailable": None,
    }
    coverage_notice = coverage_notices.get(coverage_notice, coverage_notice)
    field_notice = (
        "Field observation times unavailable; event/retrieval times only."
        if quality.get("market_timestamp") is None
        else None
    )
    if quality.get("scenario_evidence"):
        ev = quality["scenario_evidence"]
        field_notice += f" IV/forward/index asynchronous ({ev['window_seconds']:.0f}s window); roots model-dependent."
    if (
        quality.get("oi_observation_timestamp") is None
        and "observation time" not in oi_notice.lower()
    ):
        oi_notice += " OI observation time unavailable."

    expiry_label = "expiry" if coverage.get("expiries") == 1 else "expiries"
    lines = [
        f"**{asset} OPTIONS GEX | {source.upper()}**",
        f"`{timestamp}`",
        "",
        "**MARKET**",
        f"{price_label}: **{_format_price(squeeze.get('currentPrice'))}**",
        f"Net GEX: **{_format_signed_currency(net)} / 1%**",
        "",
        "**GEX BREAKDOWN**",
        f"Call: {_format_signed_currency(metrics.get('callGamma'))} | Put: {_format_signed_currency(metrics.get('putGamma'))}",
        f"Gross: {gross} | {oi_label}: {_format_ratio(metrics.get('putCallRatio'))}",
        "",
        "**KEY GAMMA LEVELS**",
        f"Put concentration below price: **{_format_price(lower)}**",
        f"Call concentration above price: **{_format_price(upper)}**",
        "",
        "**VOLATILITY**",
        f"ATM IV: **{_format_volatility(iv)}**{iv_info}",
        f"7D RV (Deribit index): **{_format_volatility(rv)}**",
        f"IV − RV: **{difference}**",
        *(
            ["IV expiry and RV window may differ."]
            if iv_number is not None and rv_number is not None
            else []
        ),
        "",
        "**INTERPRETATION**",
        interpretation,
        "",
        f"**DATA QUALITY: {status}**",
        f"{_display_text(coverage.get('included_rows'))} / {_display_text(coverage.get('active'))} active instruments used • {_display_text(coverage.get('expiries'))} {expiry_label}",
        " ".join(filter(None, (oi_notice, field_notice, coverage_notice, price_notice))),
        "",
        f"`Source: {source} | Methodology: {'Estimated GEX, USD per 1%' if estimated else 'Source-reported GEX'}`",
    ]
    insert_at = lines.index("**KEY GAMMA LEVELS**")
    lines[insert_at:insert_at] = scenario_report(data.get("gamma_scenario")) + [""]
    return "\n".join(lines)


# --- Scenario calculation and visualizations ---


def calculate_scenario(asset, data):
    try:
        return gamma_profile.calculate(data, asset)
    except (KeyError, TypeError, ValueError, OverflowError, ZeroDivisionError) as exc:
        print(f"{asset}: scenario unavailable: {type(exc).__name__}")
        return None


def scenario_report(result):
    if not result or not result.get("reliable"):
        return [
            "**ZERO GAMMA / GAMMA FLIP**",
            "Unavailable — insufficient data quality or unstable model.",
        ]
    roots = result["roots"]
    if result["ambiguous"]:
        return [
            "**ZERO GAMMA / GAMMA FLIP**",
            "Multiple crossings; nearest is ambiguous.",
            f"Modelled regime: {result['regime']}",
        ]
    root = result["primary"]
    if not root:
        low, high = result["range"]
        return [
            "**ZERO GAMMA / GAMMA FLIP**",
            f"Not found within {_format_price(low)}–{_format_price(high)}.",
            f"Modelled regime: {result['regime']}",
        ]
    price, spot = root["price"], result["spot"]
    delta = spot - price
    position = "Near" if abs(delta / price) <= 0.001 else "Above" if delta > 0 else "Below"
    prefix = f"Multiple crossings ({len(roots)}); nearest: " if len(roots) > 1 else "Level: "
    return [
        "**ZERO GAMMA / GAMMA FLIP**",
        f"{prefix}**{_format_price(price)}** (model estimate)",
        f"Distance (spot − level): {'+' if delta >= 0 else '-'}{_format_price(abs(delta))} / {((spot / price - 1) * 100):+.2f}% • {position}",
        f"Modelled regime: {result['regime']} • Below: {root['below']} | Above: {root['above']}",
    ]


def create_scenario_chart(asset, data, scenario, path, interactive=False):
    if not scenario or not scenario.get("reliable"):
        raise ValueError("scenario data quality insufficient")
    x, y = scenario["grid"], scenario["values"]
    title = f"{asset} • MODELLED GAMMA PROFILE"
    disclaimer = (
        "Fixed delayed OI and IV, proportional forward; call + / put −. "
        "DEGRADED; asynchronous inputs, field times unknown; dealer inventory unknown. No prediction."
    )
    if interactive:
        fig = go.Figure()
        fig.add_trace(
            go.Scatter(
                x=x,
                y=[max(0, v) for v in y],
                mode="lines",
                line={"width": 0},
                fill="tozeroy",
                fillcolor="rgba(40,201,154,.20)",
                name="Positive",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=x,
                y=[min(0, v) for v in y],
                mode="lines",
                line={"width": 0},
                fill="tozeroy",
                fillcolor="rgba(240,113,120,.20)",
                name="Negative",
            )
        )
        fig.add_trace(
            go.Scatter(
                x=x,
                y=y,
                mode="lines",
                name="Net GEX",
                line={"color": "#00bfa5", "width": 3},
                hovertemplate="Index $%{x:,.2f}<br>Net GEX $%{y:,.2f} / 1%<extra></extra>",
            )
        )
        fig.add_hline(y=0, line_color="#cbd5e1")
        fig.add_vline(
            x=scenario["spot"],
            line_dash="dash",
            line_color="#ffb74d",
            annotation_text="Current index",
        )
        for i, root in enumerate(scenario["roots"]):
            fig.add_vline(
                x=root["price"],
                line_dash="dot",
                line_color="#f06292",
                annotation_text=f"Flip {i + 1}",
            )
        fig.update_layout(
            title=f"{title}<br><sup>{_format_data_timestamp(data)}</sup>",
            template="plotly_dark",
            xaxis_title="Hypothetical index (USD)",
            yaxis_title="Modelled net GEX (USD per 1%)",
            annotations=list(fig.layout.annotations or [])
            + [dict(text=disclaimer, x=0.5, y=-0.22, xref="paper", yref="paper", showarrow=False)],
            margin=dict(b=150),
        )
        fig.write_html(path, include_plotlyjs="cdn", full_html=True, config={"responsive": True})
    else:
        fig, ax = plt.subplots(figsize=(12, 6), facecolor="#101827")
        ax.set_facecolor("#101827")
        ax.plot(x, y, color="#50d3ba", linewidth=2, label="Net GEX")
        ax.fill_between(
            x, y, 0, where=[v >= 0 for v in y], color="#28c99a", alpha=0.18, interpolate=True
        )
        ax.fill_between(
            x, y, 0, where=[v < 0 for v in y], color="#f07178", alpha=0.18, interpolate=True
        )
        ax.axhline(0, color="white", lw=0.8)
        ax.axvline(scenario["spot"], color="#ffb74d", ls="--", label="Current index")
        for i, root in enumerate(scenario["roots"]):
            ax.axvline(
                root["price"],
                color="#f06292",
                ls=":",
                label="Zero gamma / flip" if i == 0 else None,
            )
        ax.set_title(title + "\n" + _format_data_timestamp(data), color="white")
        ax.set_xlabel("Hypothetical index (USD)", color="white")
        ax.set_ylabel("Modelled net GEX (USD / 1%)", color="white")
        ax.tick_params(colors="white")
        ax.legend(facecolor="#101827", labelcolor="white")
        fig.text(0.5, 0.02, disclaimer, ha="center", color="#cbd5e1", fontsize=8)
        fig.tight_layout(rect=(0, 0.06, 1, 1))
        fig.savefig(path, dpi=140, facecolor=fig.get_facecolor())
        plt.close(fig)
    return path


# --- Discord delivery and message state ---


def load_old_messages():
    try:
        with open(MESSAGE_FILE) as f:
            data = json.load(f)
        # Legacy list has no asset mapping; keep until both assets are replaced.
        if isinstance(data, list):
            return {"legacy": [str(x) for x in data]}
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_message_ids(message_ids):
    temp = MESSAGE_FILE + ".tmp"
    with open(temp, "w") as f:
        json.dump(message_ids, f)
    os.replace(temp, MESSAGE_FILE)


def delete_message(message_id):
    parts = urlsplit(DISCORD_WEBHOOK_URL)
    url = urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            parts.path.rstrip("/") + "/messages/" + str(message_id),
            parts.query,
            "",
        )
    )
    for attempt in range(3):
        try:
            response = requests.delete(url, timeout=30)
            if response.status_code in (200, 204):
                print(f"Deleted old message {message_id}")
                return True
            if response.status_code == 404:
                try:
                    code = response.json().get("code")
                except (ValueError, AttributeError):
                    code = None
                # Unknown webhook, channel, or thread is not proof that the
                # message was deleted. Only Discord's Unknown Message is safe.
                if code == 10008:
                    print(f"Old message {message_id} already absent")
                    return True
                print(f"Cannot confirm deletion of {message_id}: HTTP 404 (Discord code {code})")
                return False
            if response.status_code == 429 and attempt < 2:
                try:
                    delay = float(response.json().get("retry_after", 1))
                except (ValueError, TypeError, AttributeError):
                    delay = 1
                time.sleep(max(0, min(delay, 10)))
                continue
            if response.status_code >= 500 and attempt < 2:
                time.sleep(attempt + 1)
                continue
            print(f"Failed to delete old message {message_id}: HTTP {response.status_code}")
            return False
        except requests.RequestException as exc:
            print(f"Failed to delete old message {message_id}: {type(exc).__name__}")
            if attempt < 2:
                time.sleep(attempt + 1)
    return False


def send_discord(asset, message, image_paths):
    if isinstance(image_paths, (str, os.PathLike)):
        image_paths = [image_paths]
    # Reject rather than silently truncate values or warnings. Discord content is
    # limited to 2,000 characters; UTF-16 counting is conservative for emoji.
    if len(message.encode("utf-16-le")) // 2 > 2000:
        raise ValueError("Discord message exceeds 2000 characters")
    parts = urlsplit(DISCORD_WEBHOOK_URL)
    query = dict(parse_qsl(parts.query, keep_blank_values=True))
    query["wait"] = "true"
    webhook_url = urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))
    with ExitStack() as stack:
        files = {
            f"files[{i}]": (
                os.path.basename(path),
                stack.enter_context(open(path, "rb")),
                ("text/html" if str(path).lower().endswith(".html") else "image/png"),
            )
            for i, path in enumerate(image_paths)
        }
        response = requests.post(
            webhook_url,
            data={"payload_json": json.dumps({"content": message})},
            files=files,
            timeout=60,
        )
    response.raise_for_status()
    message_id = response.json()["id"]
    print(f"{asset} message sent: {message_id}")
    return message_id


def snapshot_fingerprint(data):
    """Hash economic inputs/results, excluding retrieval-time-only metadata."""
    stable = {
        key: data.get(key)
        for key in (
            "source",
            "metrics",
            "squeezeLevels",
            "profile",
            "expiry_profile",
            "volatilityData",
            "quality",
            "instrument_ledger",
            "gamma_scenario",
        )
    }
    if isinstance(stable.get("quality"), dict):
        stable["quality"] = {
            k: v
            for k, v in stable["quality"].items()
            if k not in ("collection_started_at", "collection_finished_at")
        }
    return hashlib.sha256(json.dumps(stable, sort_keys=True, allow_nan=False).encode()).hexdigest()


# --- Scheduled-run orchestration ---


def main():
    if not DISCORD_WEBHOOK_URL:
        raise RuntimeError("DISCORD_WEBHOOK_URL is required")
    pages_dir = os.getenv("PAGES_OUTPUT_DIR")
    pages_base = os.getenv("PAGES_BASE_URL", "").rstrip("/")
    pages_ready = set()
    if pages_dir:
        os.makedirs(pages_dir, exist_ok=True)
        for name in ("btc.html", "eth.html", "index.html"):
            path = os.path.join(pages_dir, name)
            if os.path.exists(path):
                os.remove(path)
    state = load_old_messages()
    failed = False
    succeeded = []
    # IDs pending deletion survive failures and are retried on the next run.
    pending = state.get("pending", [])
    if not isinstance(pending, list):
        pending = []
    state["pending"] = [mid for mid in pending if not delete_message(mid)]
    save_message_ids(state)
    with tempfile.TemporaryDirectory() as directory:
        for asset in ASSETS:
            try:
                data = get_gamma_data(asset)
                if data.get("source") == "Deribit" and data.get("instrument_ledger"):
                    try:
                        data = synchronized_snapshot.acquire(asset, data)
                    except (
                        requests.RequestException,
                        ValueError,
                        TypeError,
                        KeyError,
                        OSError,
                        OverflowError,
                    ) as exc:
                        print(
                            f"{asset}: bounded scenario snapshot unavailable: {type(exc).__name__}"
                        )
                data["gamma_scenario"] = calculate_scenario(asset, data)
                sources.archive_calculation(asset, data)
                fingerprint = snapshot_fingerprint(data)
                fingerprints = state.setdefault("fingerprints", {})
                if not isinstance(fingerprints, dict):
                    fingerprints = state["fingerprints"] = {}
                if state.get(asset) and fingerprints.get(asset) == fingerprint:
                    print(f"{asset}: verified refresh unchanged; retaining existing Discord report")
                    if pages_dir and data.get("expiry_profile"):
                        try:
                            create_interactive_3d(
                                asset, data, os.path.join(pages_dir, f"{asset.lower()}.html")
                            )
                            pages_ready.add(asset)
                        except Exception as exc:
                            print(f"{asset}: Pages chart unavailable: {type(exc).__name__}")
                    succeeded.append(asset)
                    continue
                chart = create_chart(
                    asset, data, os.path.join(directory, f"{asset.lower()}_gamma.png")
                )
                charts = [chart]
                message = build_message(asset, data)
                scenario = data.get("gamma_scenario")
                if scenario and scenario.get("reliable"):
                    try:
                        charts.append(
                            create_scenario_chart(
                                asset,
                                data,
                                scenario,
                                os.path.join(directory, f"{asset.lower()}_gamma_profile.png"),
                            )
                        )
                        charts.append(
                            create_scenario_chart(
                                asset,
                                data,
                                scenario,
                                os.path.join(directory, f"{asset.lower()}_gamma_profile.html"),
                                interactive=True,
                            )
                        )
                        message += f"\n`Gamma profile: {asset.lower()}_gamma_profile.html (HTML; requires internet)`"
                    except Exception as exc:
                        print(f"{asset}: gamma profile chart unavailable: {type(exc).__name__}")
                        message += "\n`Gamma profile chart unavailable`"
                try:
                    data_3d = get_3d_data(asset, data)
                    if data_3d is None:
                        raise ValueError("no expiry data")
                    charts.append(
                        create_3d_chart(
                            asset, data_3d, os.path.join(directory, f"{asset.lower()}_gamma_3d.png")
                        )
                    )
                    try:
                        interactive = create_interactive_3d(
                            asset,
                            data_3d,
                            os.path.join(directory, f"{asset.lower()}_gamma_3d_interaktif.html"),
                        )
                        charts.append(interactive)
                        message += (
                            f"\n`3D GEX chart: {os.path.basename(interactive)} (HTML attachment)`"
                        )
                        if pages_dir:
                            shutil.copyfile(
                                interactive, os.path.join(pages_dir, f"{asset.lower()}.html")
                            )
                            pages_ready.add(asset)
                        if pages_base:
                            message += f"\nInteractive chart (after deploy): {pages_base}/{asset.lower()}.html"
                    except Exception as exc:
                        print(f"{asset}: interactive chart unavailable: {type(exc).__name__}")
                        message += "\n`Interactive 3D HTML unavailable`"
                except Exception as exc:
                    print(f"{asset}: 3D chart unavailable: {type(exc).__name__}")
                    message += "\n`3D chart unavailable`"
                message_id = send_discord(asset, message, charts)
                old = state.get(asset)
                state[asset] = message_id
                fingerprints[asset] = fingerprint
                if old:
                    state["pending"].append(old)
                # Persist the new ID before attempting deletion.
                save_message_ids(state)
                if old and delete_message(old):
                    state["pending"].remove(old)
                    save_message_ids(state)
                succeeded.append(asset)
            except Exception as exc:
                # Avoid logging webhook URL or credentials from request exceptions.
                print(f"{asset} failed: {type(exc).__name__}")
                failed = True
    if len(succeeded) == len(ASSETS):
        legacy = state.get("legacy", [])
        state["pending"].extend(legacy if isinstance(legacy, list) else [])
        state.pop("legacy", None)
        save_message_ids(state)
        state["pending"] = [mid for mid in state["pending"] if not delete_message(mid)]
        save_message_ids(state)
    if pages_dir and pages_ready == set(ASSETS):
        index = """<!doctype html><html lang="id"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>CGW Gamma Surface</title><style>body{font:18px system-ui;background:#101827;color:#e7edf5;max-width:720px;margin:10vh auto;padding:24px}a{color:#54deb4;display:inline-block;margin:12px 24px 12px 0}small{color:#bbc9da}</style><h1>CGW • Gamma Surface</h1><p>Model 3D interaktif BTC dan ETH dari snapshot workflow terakhir.</p><p><a href="btc.html">Buka BTC →</a><a href="eth.html">Buka ETH →</a></p><p><small>Estimasi OI, bukan posisi dealer aktual atau prediksi. Periksa waktu pada masing-masing grafik; halaman tidak real-time.</small></p></html>"""
        with open(os.path.join(pages_dir, "index.html"), "w", encoding="utf-8") as file:
            file.write(index)
    if state.get("pending"):
        print(
            f"WARNING: {len(state['pending'])} old message(s) still pending deletion; will retry next run. Check webhook, thread and permissions."
        )
        failed = True
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
