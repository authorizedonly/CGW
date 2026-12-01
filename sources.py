"""Public exchange fallback estimates, not actual dealer positioning."""
import math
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
    if not profile or not any(call or put for call, put in profile.values()):
        raise ValueError(f'{source}: no usable nonzero option gamma and open interest')
    calls = sum(v[0] for v in profile.values())
    puts = sum(v[1] for v in profile.values())
    return {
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
                     number(item.get('gamma')), number(item.get('indexPrice')), expiry.date().isoformat()))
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
            rows.append((strike, parts[3], oi, gamma, price, expiry.date().isoformat()))
        except (ValueError, OverflowError, ZeroDivisionError):
            continue
    return estimate(asset, 'Deribit', rows)
