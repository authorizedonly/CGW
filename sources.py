"""Public exchange fallback estimates, not actual dealer positioning."""

import hashlib
import json
import math
import os
import statistics
import tempfile
from collections import defaultdict
from datetime import datetime, timezone

import requests


def number(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def get_json(url, params):
    """Collect and optionally archive successful public responses only."""
    response = requests.get(url, params=params, timeout=30)
    response.raise_for_status()
    payload = response.json()
    output_dir = os.getenv("RAW_SNAPSHOT_DIR")
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)
        captured = datetime.now(timezone.utc)
        # These are public market endpoints only. Never archive private headers or secrets.
        record = {
            "url": url,
            "params": params,
            "retrieved_at": captured.isoformat(),
            "response": payload,
        }
        encoded = json.dumps(record, sort_keys=True, allow_nan=False).encode("utf-8")
        prefix = (
            captured.strftime("%Y%m%dT%H%M%S%fZ")
            + "_"
            + hashlib.sha256(encoded).hexdigest()[:12]
            + "_"
        )
        with tempfile.NamedTemporaryFile(
            mode="wb", prefix=prefix, suffix=".json", dir=output_dir, delete=False
        ) as file:
            file.write(encoded)
    return payload


def estimate(asset, source, rows):
    profile = defaultdict(lambda: [0.0, 0.0])
    expiry_profile = defaultdict(lambda: [0.0, 0.0])
    call_oi = put_oi = 0.0
    prices = []
    iv_rows = []
    included = 0
    for row in rows:
        strike, side, oi, gamma, price = row[:5]
        expiry = row[5] if len(row) > 5 else None
        if (
            side not in ("C", "P")
            or any(v is None or not math.isfinite(v) for v in (strike, oi, gamma, price))
            or strike <= 0
            or oi <= 0
            or gamma < 0
            or price <= 0
        ):
            continue
        included += 1
        # OI is in base-coin units; gamma is delta change per $1.
        exposure = gamma * oi * price * price * 0.01
        signed = exposure if side == "C" else -exposure
        profile[strike][0 if side == "C" else 1] += signed
        if expiry:
            expiry_profile[(expiry, strike)][0 if side == "C" else 1] += signed
        call_oi += oi if side == "C" else 0
        put_oi += oi if side == "P" else 0
        prices.append(price)
        iv = number(row[6]) if len(row) > 6 else None
        if iv is not None and iv > 0 and expiry:
            iv_rows.append((expiry, strike, price, oi, iv))
    if not profile or not any(call or put for call, put in profile.values()):
        raise ValueError(f"{source}: no usable nonzero option gamma and open interest")
    calls = sum(v[0] for v in profile.values())
    puts = sum(v[1] for v in profile.values())
    iv_info = {}
    if iv_rows:
        nearest_expiry = min(r[0] for r in iv_rows)
        candidates = [r for r in iv_rows if r[0] == nearest_expiry]
        nearest_strike = min(candidates, key=lambda r: (abs(r[1] / r[2] - 1), r[1]))[1]
        selected = [r for r in candidates if r[1] == nearest_strike]
        iv_info = {
            "impliedVol": f"{sum(r[3] * r[4] for r in selected) / sum(r[3] for r in selected):.6f}%",
            "ivExpiry": nearest_expiry,
            "ivStrike": nearest_strike,
        }
    return {
        "volatilityData": iv_info,
        "source": source,
        "estimated": True,
        "observedAt": datetime.now(timezone.utc).isoformat(),
        "metrics": {
            "netGamma": calls + puts,
            "callGamma": calls,
            "putGamma": puts,
            "grossGamma": calls - puts,
            "putCallRatio": put_oi / call_oi if call_oi else None,
        },
        "coverage": {
            "included_rows": included,
            "input_rows": len(rows),
            "excluded_rows": len(rows) - included,
            "expiries": len({key[0] for key in expiry_profile}),
        },
        "quality": {
            "status": "DEGRADED",
            "market_timestamp": None,
            "oi_observation_timestamp": None,
            "oi_notice": "Deribit OI dilaporkan tertunda 8 jam"
            if source == "Deribit"
            else "Keterlambatan OI Bybit tidak terverifikasi",
            "coverage": "Cakupan instrumen aktif belum diverifikasi",
        },
        "squeezeLevels": {"currentPrice": sorted(prices)[len(prices) // 2]},
        "profile": [{"strike": k, "call": v[0], "put": v[1]} for k, v in sorted(profile.items())],
        "expiry_profile": [
            {"expiry": expiry, "strike": strike, "call": v[0], "put": v[1]}
            for (expiry, strike), v in sorted(expiry_profile.items())
        ],
    }


def bybit(asset):
    data = get_json(
        "https://api.bybit.com/v5/market/tickers", {"category": "option", "baseCoin": asset}
    )
    if data.get("retCode") != 0:
        raise ValueError("Bybit API error: " + str(data.get("retMsg", "unknown")))
    rows = []
    seen = set()
    for item in data.get("result", {}).get("list", []):
        symbol = item.get("symbol")
        if symbol in seen:
            raise ValueError("Bybit duplicate instrument")
        seen.add(symbol)
        parts = item.get("symbol", "").split("-")
        if len(parts) != 4 or parts[0] != asset:
            continue
        try:
            expiry = datetime.strptime(parts[1], "%d%b%y").replace(hour=8, tzinfo=timezone.utc)
        except ValueError:
            continue
        if expiry <= datetime.now(timezone.utc):
            continue
        rows.append(
            (
                number(parts[2]),
                parts[3],
                number(item.get("openInterest")),
                number(item.get("gamma")),
                number(item.get("indexPrice")),
                expiry.date().isoformat(),
                (
                    number(item.get("markIv")) * 100
                    if number(item.get("markIv")) is not None
                    else None
                ),
            )
        )
    return estimate(asset, "Bybit", rows)


def deribit(asset):
    """Join one REST snapshot with active inverse option metadata and index.

    OI is already in base-coin units; multiplying it by contract size again
    would double-count. Prices/IV in summaries have no per-field timestamp.
    """
    start = datetime.now(timezone.utc)
    base = "https://www.deribit.com/api/v2/public/"
    meta = get_json(
        base + "get_instruments", {"currency": asset, "kind": "option", "expired": "false"}
    )
    index = get_json(base + "get_index_price", {"index_name": f"{asset.lower()}_usd"})
    data = get_json(base + "get_book_summary_by_currency", {"currency": asset, "kind": "option"})
    now = datetime.now(timezone.utc)
    if (now - start).total_seconds() > 90:
        raise ValueError("Deribit snapshot collection exceeded 90 seconds")
    if not all(isinstance(x, dict) and "error" not in x for x in (meta, index, data)):
        raise ValueError("Deribit API error or invalid response")
    if not isinstance(meta.get("result"), list) or not isinstance(data.get("result"), list):
        raise ValueError("Deribit metadata or summary missing")
    index_result = index.get("result")
    price = number(index_result.get("index_price")) if isinstance(index_result, dict) else None
    if price is None or price <= 0:
        raise ValueError("Deribit index price unavailable")
    active = {}
    for inst in meta["result"]:
        if not isinstance(inst, dict):
            raise ValueError("Malformed instrument metadata")
        name = inst.get("instrument_name")
        parts = name.split("-") if isinstance(name, str) else []
        # Only BTC/ETH coin-settled inverse options, never USDC linear.
        if len(parts) != 4 or parts[0] != asset:
            continue
        if name in active:
            raise ValueError("Deribit duplicate instrument metadata")
        if inst.get("is_active") is not True or inst.get("state") != "open":
            continue
        expiry = number(inst.get("expiration_timestamp"))
        strike = number(inst.get("strike"))
        size = number(inst.get("contract_size"))
        side = {"call": "C", "put": "P"}.get(inst.get("option_type"))
        if (
            inst.get("kind") != "option"
            or inst.get("base_currency") != asset
            or strike is None
            or strike <= 0
            or size is None
            or size <= 0
            or expiry is None
            or side is None
            or parts[3] != side
            or number(parts[2]) != strike
        ):
            raise ValueError("Deribit invalid instrument metadata")
        if expiry <= now.timestamp() * 1000:
            continue
        active[name] = (strike, side, expiry, size)
    if not active:
        raise ValueError("Deribit no active inverse option metadata")
    summaries = {}
    for item in data["result"]:
        if not isinstance(item, dict):
            raise ValueError("Malformed Deribit summary row")
        name = item.get("instrument_name")
        if name in summaries:
            raise ValueError("Deribit duplicate instrument summary")
        summaries[name] = item
    missing = set(active) - set(summaries)
    if missing:
        raise ValueError(f"Deribit incomplete chain: {len(missing)} active instruments missing")
    rows, excluded_zero, ledger = [], 0, []
    for name, (strike, side, expiry_ms, size) in sorted(active.items()):
        item = summaries[name]
        forward, iv, oi = (
            number(item.get(k)) for k in ("underlying_price", "mark_iv", "open_interest")
        )
        if oi is None or oi < 0:
            raise ValueError(f"Deribit invalid OI for {name}")
        if oi == 0:
            excluded_zero += 1
            continue
        if forward is None or forward <= 0 or iv is None or iv <= 0:
            raise ValueError(f"Deribit missing forward or IV for {name} with open interest")
        years = (expiry_ms / 1000 - now.timestamp()) / (365 * 86400)
        sigma = iv / 100
        d1 = (math.log(forward / strike) + 0.5 * sigma * sigma * years) / (sigma * math.sqrt(years))
        gamma_forward = math.exp(-0.5 * d1 * d1) / (
            forward * sigma * math.sqrt(2 * math.pi * years)
        )
        # Sticky proportional forward: dF/dS = F/S; d²F/dS² = 0.
        gamma_spot = gamma_forward * (forward / price) ** 2
        expiry = datetime.fromtimestamp(expiry_ms / 1000, timezone.utc).date().isoformat()
        rows.append((strike, side, oi, gamma_spot, price, expiry, iv))
        ledger.append(
            {
                "instrument": name,
                "strike": strike,
                "side": side,
                "expiry_ms": expiry_ms,
                "contract_size_base": size,
                "oi_base": oi,
                "forward": forward,
                "index": price,
                "mark_iv_percent": iv,
                "gamma_forward": gamma_forward,
                "gamma_spot_model": gamma_spot,
                "signed_gex": gamma_spot * oi * price * price * 0.01 * (1 if side == "C" else -1),
            }
        )
    result = estimate(asset, "Deribit", rows)
    result["observedAt"] = now.isoformat()
    result["coverage"].update(
        {"active": len(active), "zero_oi": excluded_zero, "missing_summary": len(missing)}
    )
    result["quality"]["coverage"] = (
        "Active inverse metadata joined; exchange field timestamps unavailable"
    )
    result["quality"]["collection_started_at"] = start.isoformat()
    result["quality"]["collection_finished_at"] = now.isoformat()
    result["price_type"] = "Deribit index"
    result["instrument_ledger"] = ledger
    return result


def realized_volatility_7d(asset, now=None):
    """Annualized 7-day historical volatility from hourly Deribit index prices."""
    now = now or datetime.now(timezone.utc)
    data = get_json(
        "https://www.deribit.com/api/v2/public/get_index_chart_data",
        {"index_name": f"{asset.lower()}_usd", "range": "1m"},
    )
    if not isinstance(data, dict) or not isinstance(data.get("result"), list):
        raise ValueError("Deribit index history unavailable")
    end = now.timestamp() * 1000
    start = end - 7 * 86400 * 1000
    points = {}
    for item in data["result"]:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        ts, price = number(item[0]), number(item[1])
        if ts is not None and price is not None and price > 0 and start <= ts <= end:
            points[ts] = price
    series = sorted(points.items())
    # Reject stale, short or irregular data instead of fabricating 7-day RV.
    if (
        len(series) < 155
        or not series
        or end - series[-1][0] > 2 * 3600 * 1000
        or series[-1][0] - series[0][0] < 6.4 * 86400 * 1000
    ):
        raise ValueError("Deribit index history incomplete or stale")
    returns = []
    for (t1, p1), (t2, p2) in zip(series, series[1:]):
        delta = t2 - t1
        if not 0.9 * 3600 * 1000 <= delta <= 1.1 * 3600 * 1000:
            raise ValueError("Deribit index history is not hourly")
        returns.append(math.log(p2 / p1))
    return statistics.stdev(returns) * math.sqrt(365 * 24) * 100


def archive_calculation(asset, data):
    """Store normalized per-instrument inputs and results with the raw responses."""
    directory = os.getenv("RAW_SNAPSHOT_DIR")
    if not directory:
        return
    os.makedirs(directory, exist_ok=True)
    payload = json.dumps(
        {"asset": asset, "snapshot": data}, sort_keys=True, allow_nan=False
    ).encode("utf8")
    prefix = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "_normalized_" + asset + "_"
    with tempfile.NamedTemporaryFile(
        mode="wb", prefix=prefix, suffix=".json", dir=directory, delete=False
    ) as file:
        file.write(payload)


def reference_index_price(asset):
    """Fetch an independent spot index to sanity-check CryptoGamma snapshots."""
    data = get_json(
        "https://www.deribit.com/api/v2/public/get_index_price",
        {"index_name": f"{asset.lower()}_usd"},
    )
    result = data.get("result") if isinstance(data, dict) else None
    price = number(result.get("index_price")) if isinstance(result, dict) else None
    if price is None or price <= 0:
        raise ValueError("Deribit index price unavailable")
    return price
