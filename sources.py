"""Public exchange fallback estimates, not actual dealer positioning."""
import math
import statistics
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
    response = requests.get(url, params=params, timeout=30)
    response.raise_for_status()
    return response.json()


def estimate(asset, source, rows):
    profile = defaultdict(lambda: [0.0, 0.0])
    expiry_profile = defaultdict(lambda: [0.0, 0.0])
    call_oi = put_oi = 0.0
    prices = []
    iv_rows = []
    for row in rows:
        strike, side, oi, gamma, price = row[:5]
        expiry = row[5] if len(row) > 5 else None
        if (side not in ('C', 'P') or any(v is None or not math.isfinite(v) for v in (strike, oi, gamma, price))
                or strike <= 0 or oi <= 0 or gamma < 0 or price <= 0):
            continue
        # OI is in base-coin units; gamma is delta change per $1.
        exposure = gamma * oi * price * price * .01
        signed = exposure if side == 'C' else -exposure
        profile[strike][0 if side == 'C' else 1] += signed
        if expiry:
            expiry_profile[(expiry, strike)][0 if side == 'C' else 1] += signed
        call_oi += oi if side == 'C' else 0
        put_oi += oi if side == 'P' else 0
        prices.append(price)
        iv = number(row[6]) if len(row) > 6 else None
        if iv is not None and iv > 0 and expiry:
            iv_rows.append((expiry, strike, price, oi, iv))
    if not profile or not any(call or put for call, put in profile.values()):
        raise ValueError(f'{source}: no usable nonzero option gamma and open interest')
    calls = sum(v[0] for v in profile.values())
    puts = sum(v[1] for v in profile.values())
    iv_info = {}
    if iv_rows:
        nearest_expiry = min(r[0] for r in iv_rows)
        candidates = [r for r in iv_rows if r[0] == nearest_expiry]
        nearest_strike = min(candidates, key=lambda r: (abs(r[1] / r[2] - 1), r[1]))[1]
        selected = [r for r in candidates if r[1] == nearest_strike]
        iv_info = {'impliedVol': f'{sum(r[3] * r[4] for r in selected) / sum(r[3] for r in selected):.6f}%',
                   'ivExpiry': nearest_expiry, 'ivStrike': nearest_strike}
    return {
        'volatilityData': iv_info,
        'source': source, 'estimated': True,
        'observedAt': datetime.now(timezone.utc).isoformat(),
        'metrics': {'netGamma': calls + puts, 'callGamma': calls, 'putGamma': puts,
                    'putCallRatio': put_oi / call_oi if call_oi else None},
        'squeezeLevels': {'currentPrice': sorted(prices)[len(prices)//2]},
        'profile': [{'strike': k, 'call': v[0], 'put': v[1]} for k, v in sorted(profile.items())],
        'expiry_profile': [{'expiry': expiry, 'strike': strike, 'call': v[0], 'put': v[1]}
                           for (expiry, strike), v in sorted(expiry_profile.items())],
    }


def bybit(asset):
    data = get_json('https://api.bybit.com/v5/market/tickers', {'category': 'option', 'baseCoin': asset})
    if data.get('retCode') != 0:
        raise ValueError('Bybit API error: ' + str(data.get('retMsg', 'unknown')))
    rows = []
    for item in data.get('result', {}).get('list', []):
        parts = item.get('symbol', '').split('-')
        if len(parts) != 4 or parts[0] != asset:
            continue
        try:
            expiry = datetime.strptime(parts[1], '%d%b%y').replace(hour=8, tzinfo=timezone.utc)
        except ValueError:
            continue
        if expiry <= datetime.now(timezone.utc):
            continue
        rows.append((number(parts[2]), parts[3], number(item.get('openInterest')),
                     number(item.get('gamma')), number(item.get('indexPrice')), expiry.date().isoformat(),
                     (number(item.get('markIv')) * 100 if number(item.get('markIv')) is not None else None)))
    return estimate(asset, 'Bybit', rows)


def deribit(asset):
    data = get_json('https://www.deribit.com/api/v2/public/get_book_summary_by_currency',
                    {'currency': asset, 'kind': 'option'})
    if 'error' in data or not isinstance(data.get('result'), list):
        raise ValueError('Deribit API error or invalid response')
    now = datetime.now(timezone.utc)
    rows = []
    for item in data['result']:
        parts = item.get('instrument_name', '').split('-')
        # Restrict to inverse coin-denominated contracts (exclude USDC options).
        if len(parts) != 4 or parts[0] != asset:
            continue
        try:
            expiry = datetime.strptime(parts[1], '%d%b%y').replace(hour=8, tzinfo=timezone.utc)
            years = (expiry - now).total_seconds() / (365 * 86400)
            strike, price = number(parts[2]), number(item.get('underlying_price'))
            iv, oi = number(item.get('mark_iv')), number(item.get('open_interest'))
            if any(v is None or v <= 0 for v in (years, strike, price, iv, oi)):
                continue
            sigma = iv / 100
            d1 = (math.log(price / strike) + .5 * sigma * sigma * years) / (sigma * math.sqrt(years))
            gamma = math.exp(-.5 * d1 * d1) / (price * sigma * math.sqrt(2 * math.pi * years))
            rows.append((strike, parts[3], oi, gamma, price, expiry.date().isoformat(), iv))
        except (ValueError, OverflowError, ZeroDivisionError):
            continue
    return estimate(asset, 'Deribit', rows)


def realized_volatility_7d(asset, now=None):
    """Annualized 7-day historical volatility from hourly Deribit index prices."""
    now = now or datetime.now(timezone.utc)
    data = get_json('https://www.deribit.com/api/v2/public/get_index_chart_data',
                    {'index_name': f'{asset.lower()}_usd', 'range': '1m'})
    if not isinstance(data, dict) or not isinstance(data.get('result'), list):
        raise ValueError('Deribit index history unavailable')
    end = now.timestamp() * 1000
    start = end - 7 * 86400 * 1000
    points = {}
    for item in data['result']:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        ts, price = number(item[0]), number(item[1])
        if ts is not None and price is not None and price > 0 and start <= ts <= end:
            points[ts] = price
    series = sorted(points.items())
    # Reject stale, short or irregular data instead of fabricating 7-day RV.
    if (len(series) < 155 or not series or end - series[-1][0] > 2 * 3600 * 1000
            or series[-1][0] - series[0][0] < 6.4 * 86400 * 1000):
        raise ValueError('Deribit index history incomplete or stale')
    returns = []
    for (t1, p1), (t2, p2) in zip(series, series[1:]):
        delta = t2 - t1
        if not 0.9 * 3600 * 1000 <= delta <= 1.1 * 3600 * 1000:
            raise ValueError('Deribit index history is not hourly')
        returns.append(math.log(p2 / p1))
    return statistics.stdev(returns) * math.sqrt(365 * 24) * 100


def reference_index_price(asset):
    """Fetch an independent spot index to sanity-check CryptoGamma snapshots."""
    data = get_json('https://www.deribit.com/api/v2/public/get_index_price',
                    {'index_name': f'{asset.lower()}_usd'})
    result = data.get('result') if isinstance(data, dict) else None
    price = number(result.get('index_price')) if isinstance(result, dict) else None
    if price is None or price <= 0:
        raise ValueError('Deribit index price unavailable')
    return price
